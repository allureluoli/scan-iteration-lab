import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DATA = Path(os.environ.get('SCANLAB_DATA', '/var/lib/3d-scan-lab'))
STAGES = ['照片检查', '特征提取', '特征匹配', '相机定位', '去畸变', '导入场景', '稠密点云', '网格重建', '网格优化', '纹理生成', '模型导出']

@contextmanager
def connect():
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATA / 'jobs.sqlite', timeout=15)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA journal_mode=WAL')
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def init():
    for sub in ['jobs', 'tmp']:
        (DATA / sub).mkdir(parents=True, exist_ok=True)
    with connect() as con:
        con.execute('''CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL,
          created REAL NOT NULL, updated REAL NOT NULL, payload TEXT NOT NULL)''')

def save(job):
    job['updated'] = time.time()
    with connect() as con:
        con.execute('''INSERT INTO jobs VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
          name=excluded.name,status=excluded.status,updated=excluded.updated,payload=excluded.payload''',
                    (job['id'], job['name'], job['status'], job['created'], job['updated'], json.dumps(job, ensure_ascii=False)))

def get(job_id):
    with connect() as con:
        row = con.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()
    return json.loads(row[0]) if row else None

def jobs():
    with connect() as con:
        rows = con.execute('SELECT payload FROM jobs ORDER BY created DESC').fetchall()
    return [json.loads(row[0]) for row in rows]

def claim():
    with connect() as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute("SELECT payload FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
        if not row:
            return None
        job = json.loads(row[0])
        job['status'] = 'running'
        job['started'] = time.time()
        job.pop('finished', None)
        con.execute('UPDATE jobs SET status=?,updated=?,payload=? WHERE id=?', ('running', time.time(), json.dumps(job, ensure_ascii=False), job['id']))
    return job

def base_directory(job_id):
    # IDs are server-generated; never accept a path from the client.
    import re
    if not re.fullmatch(r'[a-f0-9]{32}', job_id):
        raise ValueError('无效任务编号')
    return DATA / 'jobs' / job_id

def directory(job_id, revision=None):
    base = base_directory(job_id)
    if revision is None:
        job = get(job_id)
        revision = job.get('revision', 1) if job else 1
    if type(revision) is not int or revision < 1:
        raise ValueError('无效重建轮次')
    return base if revision == 1 else base / 'revisions' / f'{revision:04d}'

def cancel_path(job_id):
    return base_directory(job_id) / 'cancel'

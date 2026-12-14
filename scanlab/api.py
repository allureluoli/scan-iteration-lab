import asyncio
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from pathlib import Path
from urllib.parse import urlsplit

import psutil
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field

from . import auth, store, uploads

store.init()
web = FastAPI(title='3D Scan Lab', docs_url=None, redoc_url=None, openapi_url='/api/openapi.json')
web.add_middleware(TrustedHostMiddleware, allowed_hosts=os.environ.get('SCANLAB_HOSTS', '127.0.0.1,localhost').split(','))
STATIC = Path(__file__).parent / 'static'
failures = {}
ARTIFACTS = {
    'model.glb': ('exports/model.glb', '模型 GLB'),
    'model.zip': ('exports/model.zip', 'OBJ 与纹理 ZIP'),
    'sparse.ply': ('sparse.ply', '稀疏点云 PLY'),
    'dense.ply': ('mvs/dense.ply', '稠密点云 PLY'),
    'refined.ply': ('mvs/refined.ply', '优化网格 PLY'),
    'report.json': ('exports/report.json', '模型检查报告'),
    'quality.json': ('quality.json', '照片检查报告'),
    'diagnostics.json': ('diagnostics.json', '拍摄覆盖与补拍报告'),
}
READY_STAGE = {'quality.json': 0, 'sparse.ply': 3, 'dense.ply': 6, 'refined.ply': 8, 'model.glb': 10, 'model.zip': 10, 'report.json': 10}
READY_STAGE['diagnostics.json'] = 3

def ready(job, name):
    return job['stages'][READY_STAGE[name]]['status'] == 'done'

class Guard:
    def __init__(self, app):
        self.app = app
        self.upload_slots = asyncio.Semaphore(2)

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        path = scope['path']
        headers = dict(scope['headers'])
        is_upload = scope['method'] == 'POST' and (path == '/api/jobs' or re.fullmatch(r'/api/jobs/[a-f0-9]{32}/photos', path) is not None)
        limit = uploads.MAX_UPLOAD + 1024**2 if is_upload else 65536
        if path.startswith('/api'):
            cookies = headers.get(b'cookie', b'').decode()
            from http.cookies import SimpleCookie
            parsed = SimpleCookie()
            try:
                parsed.load(cookies)
            except Exception:
                parsed = SimpleCookie()
            session = parsed.get(auth.COOKIE)
            if path != '/api/login' and not auth.valid(session.value if session else None):
                return await JSONResponse({'detail': '请先登录'}, status_code=401)(scope, receive, send)
            if scope['method'] not in {'GET', 'HEAD', 'OPTIONS'}:
                origin = headers.get(b'origin')
                if headers.get(b'x-scanlab-request') != b'1' or (origin and urlsplit(origin.decode()).netloc != headers.get(b'host', b'').decode()):
                    return await JSONResponse({'detail': '请求来源校验失败'}, status_code=403)(scope, receive, send)
        if is_upload and b'content-length' not in headers:
            return await JSONResponse({'detail': '上传请求必须提供大小'}, status_code=411)(scope, receive, send)
        try:
            declared = int(headers.get(b'content-length', b'0'))
            if declared < 0 or declared > limit:
                raise ValueError()
        except ValueError:
            return await JSONResponse({'detail': '请求大小超过限制'}, status_code=413)(scope, receive, send)
        count = 0

        async def limited_receive():
            nonlocal count
            message = await receive()
            count += len(message.get('body', b''))
            if count > limit:
                raise HTTPException(413, '请求大小超过限制')
            if is_upload and shutil.disk_usage(store.DATA).free < 10 * 1024**3:
                raise HTTPException(507, '磁盘可用空间不足 10GiB')
            return message

        async def secure_send(message):
            if message['type'] == 'http.response.start':
                message.setdefault('headers', []).extend([
                    (b'x-content-type-options', b'nosniff'),
                    (b'x-frame-options', b'DENY'),
                    (b'referrer-policy', b'same-origin'),
                    (b'content-security-policy', b"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' blob:; worker-src 'self' blob:; object-src 'none'; frame-ancestors 'none'"),
                ])
                if path.startswith('/api'):
                    message['headers'].append((b'cache-control', b'no-store'))
            await send(message)
        if is_upload:
            async with self.upload_slots:
                await self.app(scope, limited_receive, secure_send)
        else:
            await self.app(scope, limited_receive, secure_send)

class Login(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=256)

class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    scan_type: str = Field(default='object', pattern='^(object|building|indoor|outdoor|custom)$')
    capture_mode: str = Field(default='unknown', pattern='^(static_orbit|turntable|unknown)$')
    quality: str = Field(default='standard', pattern='^(fast|standard|high)$')
    threads: int = Field(default=4, ge=1, le=4)
    max_image_size: int = Field(default=1600, ge=800, le=2000)

@web.post('/api/login')
def login(body: Login, request: Request):
    ip = request.client.host
    previous = [t for t in failures.get(ip, []) if t > time.time() - 300]
    failures[ip] = previous
    if len(previous) >= 6:
        raise HTTPException(429, '登录尝试过多，请 5 分钟后重试')
    if body.username != os.environ.get('SCANLAB_USERNAME', 'admin') or not auth.verify_password(body.password):
        previous.append(time.time())
        raise HTTPException(401, '用户名或密码错误')
    failures.pop(ip, None)
    response = JSONResponse({'username': body.username})
    response.set_cookie(auth.COOKIE, auth.token(), max_age=28800, httponly=True, samesite='strict', secure=os.environ.get('SCANLAB_COOKIE_SECURE') == '1')
    return response

@web.get('/api/session')
def session():
    return {'username': os.environ.get('SCANLAB_USERNAME', 'admin')}

@web.get('/api/docs', response_class=HTMLResponse)
def api_docs():
    return '''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>3D Scan Lab API</title><style>body{background:#0b1017;color:#dce6ef;font:15px/1.8 system-ui;max-width:950px;padding:35px;margin:auto}a{color:#70e1bb}code{background:#1c2b37;padding:3px}td,th{text-align:left;padding:12px;border-bottom:1px solid #30414f}table{width:100%;border-collapse:collapse}</style><h1>3D Scan Lab · API</h1><p><a href="/">返回工作台</a> · <a href="/api/openapi.json">OpenAPI JSON</a></p><p>所有任务、日志和模型接口要求已登录的 HttpOnly 会话 Cookie。写请求还需 <code>X-ScanLab-Request: 1</code>，浏览器请求必须来自同源。</p><table><tr><th>方法</th><th>路径</th><th>用途</th></tr><tr><td>POST</td><td>/api/login</td><td>JSON username / password</td></tr><tr><td>POST</td><td>/api/logout</td><td>退出登录</td></tr><tr><td>GET</td><td>/api/session</td><td>登录状态</td></tr><tr><td>GET / POST</td><td>/api/jobs</td><td>列出任务 / multipart 上传：name、settings JSON、files</td></tr><tr><td>GET</td><td>/api/jobs/{id}</td><td>阶段、质量报告和已验证产物</td></tr><tr><td>POST</td><td>/api/jobs/{id}/cancel</td><td>取消排队或运行任务</td></tr><tr><td>POST</td><td>/api/jobs/{id}/retry</td><td>从已完成阶段后重试</td></tr><tr><td>GET</td><td>/api/jobs/{id}/logs?offset=0</td><td>读取日志及下一字节偏移，每次最多128KiB</td></tr><tr><td>GET</td><td>/api/jobs/{id}/files/{name}</td><td>只允许列出的产物；支持 Range 请求</td></tr><tr><td>GET</td><td>/api/system</td><td>真实CPU、内存、GPU传感器、磁盘和Worker状态</td></tr></table><p>默认标准质量、1600像素预处理、最多4线程；重建串行执行。未完成对应阶段的文件不会开放下载。进度是阶段状态，不是估算的全局百分比。尺寸未标定，模型不保证封闭。</p></html>'''

@web.post('/api/logout')
def logout():
    response = JSONResponse({'ok': True})
    response.delete_cookie(auth.COOKIE)
    return response

def public(job):
    result = dict(job)
    result.pop('manifest', None)
    revision = job.get('revision', 1)
    result['revision'] = revision
    result['can_append'] = job['status'] in {'completed', 'failed', 'cancelled', 'interrupted'} and not job.get('imported') and bool(job.get('manifest')) and job['photo_count'] < uploads.MAX_PHOTOS
    root = store.directory(job['id'], revision)
    result['cancel_requested'] = store.cancel_path(job['id']).exists()
    result['artifacts'] = [{'name': key, 'label': label, 'bytes': (root / rel).stat().st_size, 'url': f'/api/jobs/{job["id"]}/files/{key}?revision={revision}'} for key, (rel, label) in ARTIFACTS.items() if ready(job, key) and (root / rel).is_file()]
    result['history'] = [dict(h, downloads=[{'name': name, 'label': ARTIFACTS[name][1], 'url': f'/api/jobs/{job["id"]}/files/{name}?revision={h["revision"]}'} for name in h['available'] if name in {'model.glb', 'model.zip'}]) for h in job.get('history', [])]
    for file, key in [('quality.json', 'photo_report'), ('exports/report.json', 'model_report')]:
        try:
            result[key] = json.loads((root / file).read_text())
        except (OSError, ValueError):
            pass  # A report may still be being atomically published by the Worker.
    return result

def historical(job, revision):
    if revision is None or revision == job.get('revision', 1):
        return job.get('revision', 1), None
    previous = next((h for h in job.get('history', []) if h['revision'] == revision), None)
    if not previous:
        raise HTTPException(404, '重建轮次不存在')
    return revision, previous

@web.get('/api/jobs/{job_id}/alignment')
def alignment(job_id: str, reference: int, moving: int):
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, '任务不存在')
    if reference == moving:
        raise HTTPException(422, '请选择不同的两轮模型')
    roots = []
    fingerprint = []
    for revision in [reference, moving]:
        revision, previous = historical(job, revision)
        for name in ['model.glb', 'diagnostics.json']:
            if (previous and name not in previous['available']) or (not previous and not ready(job, name)):
                raise HTTPException(409, '两轮模型与机位报告都完成后才能自动对齐')
        root = store.directory(job_id, revision)
        roots.append(root)
        for relative in ['diagnostics.json', 'mvs/textured.obj', 'exports/model.glb']:
            try:
                info = (root / relative).stat()
            except OSError:
                return {'available': False, 'reason': '该轮缺少机位或原始网格，无法验证导出坐标；不会伪装为已对齐'}
            fingerprint.append([revision, relative, info.st_size, info.st_mtime_ns])
    if not job.get('manifest'):
        return {'available': False, 'reason': '缺少原图身份清单，无法可靠匹配两轮共同机位'}
    fingerprint.append([m['sha256'] for m in job['manifest']])
    cache = store.base_directory(job_id) / 'alignments'
    cache.mkdir(exist_ok=True)
    from .alignment import VERSION, align_roots
    key = hashlib.sha256(json.dumps([VERSION, fingerprint]).encode()).hexdigest()
    path = cache / (key + '.json')
    with (store.DATA / 'alignment.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_file():
            return json.loads(path.read_text())
        with (store.DATA / 'compute.lock').open('w') as compute:
            try:
                fcntl.flock(compute, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise HTTPException(409, '正在执行重建任务，请计算结束后再请求新的自动对齐；已缓存的对齐仍可使用')
            try:
                result = align_roots(roots[0], roots[1], job['manifest'])
            except (ValueError, OSError, KeyError, TypeError) as exc:
                result = {'available': False, 'reason': str(exc)[:240]}
        result.update(reference_revision=reference, moving_revision=moving)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False))
        temporary.replace(path)
        return result

class AlignedExportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    reference: int = Field(ge=1)
    moving: int = Field(ge=1)

@web.post('/api/jobs/{job_id}/aligned-exports',status_code=202)
def create_aligned_export(job_id: str, body: AlignedExportRequest):
    result=alignment(job_id,body.reference,body.moving)
    if not result.get('available'):
        raise HTTPException(422,'自动对齐未通过，不能导出对齐模型：'+result.get('reason','缺少可靠变换'))
    from . import aligned_jobs
    try:task=aligned_jobs.enqueue(job_id,body.reference,body.moving,result)
    except ValueError as exc:raise HTTPException(409,str(exc))
    except OSError:raise HTTPException(409,'源模型暂不可读，未开始导出')
    return aligned_jobs.public(task)

def aligned_export_task(job_id,export_id):
    from . import aligned_jobs
    task=aligned_jobs.read(export_id)
    if not task or task['job_id']!=job_id or not store.get(job_id):raise HTTPException(404,'导出任务不存在')
    return task

@web.get('/api/jobs/{job_id}/aligned-exports/{export_id}')
def aligned_export_status(job_id: str,export_id: str):
    from . import aligned_jobs
    return aligned_jobs.public(aligned_export_task(job_id,export_id))

@web.get('/api/jobs/{job_id}/aligned-exports/{export_id}/files/{name}')
def aligned_export_download(job_id: str,export_id: str,name: str):
    from . import aligned_jobs
    task=aligned_export_task(job_id,export_id);root=aligned_jobs.directory(export_id)
    if name=='export.log' and task.get('attempt'):path=root/task['attempt']/'export.log'
    elif name in aligned_jobs.FILES:
        if task['status']!='completed':raise HTTPException(409,'导出和Blender重导入验证完成后才能下载')
        path=root/'output'/name
    else:raise HTTPException(404,'导出文件不存在')
    if not path.is_file():raise HTTPException(404,'导出文件不存在')
    return FileResponse(path,filename=name,media_type='model/gltf-binary' if name.endswith('.glb') else None)

@web.get('/api/jobs/{job_id}/photos/{index}')
def photo_thumbnail(job_id: str, index: int, revision: int | None = None):
    job = store.get(job_id)
    if not job or index < 1 or index > job['photo_count']:
        raise HTTPException(404, '照片不存在')
    revision, previous = historical(job, revision)
    if previous and index > previous['photo_count']:
        raise HTTPException(404, '照片不存在')
    path = store.directory(job_id, revision) / 'thumbnails' / f'{index:04d}.jpg'
    photo_ready = previous['photo_ready'] if previous else job['stages'][0]['status'] == 'done'
    if not photo_ready or not path.is_file():
        raise HTTPException(404, '缩略图尚未生成')
    return FileResponse(path, media_type='image/jpeg')

@web.get('/api/jobs')
def list_jobs():
    return [public(job) for job in store.jobs()]

@web.get('/api/jobs/{job_id}')
def get_job(job_id: str):
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, '任务不存在')
    return public(job)

@web.post('/api/jobs', status_code=201)
async def create_job(request: Request):
    form = await request.form(max_files=201, max_fields=5)
    name = str(form.get('name', '')).strip()[:100]
    if not name:
        raise HTTPException(422, '请输入任务名称')
    try:
        settings = Settings.model_validate_json(str(form.get('settings', '{}')))
    except ValueError:
        raise HTTPException(422, '重建参数无效')
    files = form.getlist('files')
    if not files or any(not hasattr(f, 'file') for f in files):
        raise HTTPException(422, '请选择照片或 ZIP')
    import starlette.concurrency
    try:
        return await starlette.concurrency.run_in_threadpool(ingest_job, name, settings, files)
    finally:
        await form.close()

def ingest_job(name, settings, files):
    with (store.DATA / 'upload.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if sum(j['status'] in {'queued', 'running'} for j in store.jobs()) >= 10:
            raise HTTPException(409, '队列已满，最多保留 10 个待处理任务')
        job_id = secrets.token_hex(16)
        root = store.directory(job_id)
        root.mkdir()
        try:
            manifest = uploads.ingest(files, root)
            job = {'id': job_id, 'name': name, 'status': 'queued', 'created': time.time(), 'settings': settings.model_dump(), 'photo_count': len(manifest), 'manifest': manifest, 'stages': [{'name': n, 'status': 'pending'} for n in store.STAGES], 'error': None, 'resources': {}}
            store.save(job)
            return public(job)
        except Exception as exc:
            # Only the newly-created staging directory is removed on failed upload.
            shutil.rmtree(root)
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(422, str(exc)[:240] if isinstance(exc, ValueError) else '图片或 ZIP 无法读取')

@web.post('/api/jobs/{job_id}/photos', status_code=202)
async def append_photos(job_id: str, request: Request):
    form = await request.form(max_files=201, max_fields=2)
    try:
        try:
            expected = int(str(form.get('base_revision', '')))
        except ValueError:
            raise HTTPException(422, '请提供当前重建轮次 base_revision')
        files = form.getlist('files')
        if not files or any(not hasattr(f, 'file') for f in files):
            raise HTTPException(422, '请选择新增照片或 ZIP')
        import starlette.concurrency
        return await starlette.concurrency.run_in_threadpool(append_job, job_id, expected, files)
    finally:
        await form.close()

def appendable(job, expected):
    if not job:
        raise HTTPException(404, '任务不存在')
    if job['status'] not in {'completed', 'failed', 'cancelled', 'interrupted'}:
        raise HTTPException(409, '任务运行或排队中，请结束后再追加照片')
    if job.get('imported') or not job.get('manifest'):
        raise HTTPException(409, '此历史导入任务没有可复用的上传原图，请新建任务')
    if job.get('revision', 1) != expected:
        raise HTTPException(409, '任务轮次已变化，请刷新后重新选择新增照片')

def append_job(job_id, expected, files):
    with (store.DATA / 'upload.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        job = store.get(job_id)
        appendable(job, expected)
        if sum(j['status'] in {'queued', 'running'} for j in store.jobs()) >= 10:
            raise HTTPException(409, '任务队列已满')
        old_root = store.directory(job_id, expected)
        revisions = store.base_directory(job_id) / 'revisions'
        revisions.mkdir(exist_ok=True)
        staging = revisions / ('pending-' + secrets.token_hex(16))
        staging.mkdir()
        try:
            manifest = uploads.ingest(files, staging, existing=job['manifest'], minimum=1)
            for item in job['manifest']:
                source = old_root / 'originals' / item['file']
                target = staging / 'originals' / item['file']
                try:
                    os.link(source, target)
                except OSError:
                    if shutil.disk_usage(store.DATA).free - source.stat().st_size < 10 * 1024**3:
                        raise HTTPException(507, '磁盘可用空间不足以保留原图')
                    shutil.copy2(source, target)
            with store.connect() as con:
                con.execute('BEGIN IMMEDIATE')
                row = con.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()
                current = json.loads(row[0]) if row else None
                appendable(current, expected)
                if con.execute("SELECT count(*) FROM jobs WHERE status IN ('running','queued')").fetchone()[0] >= 10:
                    raise HTTPException(409, '任务队列已满')
                previous = {'revision': expected, 'photo_count': current['photo_count'], 'status': current['status'], 'finished': current.get('finished'), 'photo_ready': current['stages'][0]['status'] == 'done',
                            'available': [name for name, (rel, _) in ARTIFACTS.items() if ready(current, name) and (old_root / rel).is_file()]}
                new_revision = expected + 1
                destination = store.directory(job_id, new_revision)
                if destination.exists():
                    destination.rename(revisions / ('uncommitted-' + str(new_revision) + '-' + secrets.token_hex(8)))
                staging.rename(destination)
                current.update(revision=new_revision, photo_count=len(manifest), manifest=manifest, status='queued',
                               stages=[{'name': n, 'status': 'pending'} for n in store.STAGES], resources={}, error=None,
                               history=current.get('history', []) + [previous], updated=time.time(), stage_index=0,
                               appended_count=len(manifest)-len(job['manifest']))
                current.pop('started', None)
                current.pop('finished', None)
                store.cancel_path(job_id).unlink(missing_ok=True)
                con.execute('UPDATE jobs SET status=?,updated=?,payload=? WHERE id=?', ('queued', current['updated'], json.dumps(current, ensure_ascii=False), job_id))
            return public(current)
        except Exception as exc:
            # This directory contains only the new, unpublished upload. Existing revisions are never removed.
            if staging.exists():
                shutil.rmtree(staging)
            if isinstance(exc, HTTPException):
                raise
            raise HTTPException(422 if isinstance(exc, ValueError) else 500, str(exc)[:240] if isinstance(exc, ValueError) else '追加失败，原任务和原图已保留')

@web.post('/api/jobs/{job_id}/cancel')
def cancel_job(job_id: str):
    with store.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()
        if not row:
            raise HTTPException(404, '任务不存在')
        job = json.loads(row[0])
        if job['status'] not in {'queued', 'running'}:
            raise HTTPException(409, '该任务当前不能取消')
        store.cancel_path(job_id).touch()
        if job['status'] == 'queued':
            job.update(status='cancelled', finished=time.time(), updated=time.time())
            con.execute('UPDATE jobs SET status=?,updated=?,payload=? WHERE id=?', ('cancelled', job['updated'], json.dumps(job, ensure_ascii=False), job_id))
    return {'ok': True}

@web.post('/api/jobs/{job_id}/retry')
def retry_job(job_id: str):
    with store.connect() as con:
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()
        job = json.loads(row[0]) if row else None
        if not job or job['status'] not in {'failed', 'cancelled', 'interrupted'}:
            raise HTTPException(409, '仅失败、取消或中断任务可重试')
        if con.execute("SELECT count(*) FROM jobs WHERE status IN ('running','queued')").fetchone()[0] >= 10:
            raise HTTPException(409, '任务队列已满')
        store.cancel_path(job_id).unlink(missing_ok=True)
        job.update(status='queued', error=None, updated=time.time())
        for stage in job['stages']:
            if stage['status'] != 'done':
                stage['status'] = 'pending'
        con.execute('UPDATE jobs SET status=?,updated=?,payload=? WHERE id=?', ('queued', job['updated'], json.dumps(job, ensure_ascii=False), job_id))
    return public(job)

@web.get('/api/jobs/{job_id}/logs')
def logs(job_id: str, offset: int = 0):
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, '任务不存在')
    path = store.directory(job_id, job.get('revision', 1)) / 'job.log'
    if not path.exists():
        return {'text': '', 'offset': 0}
    with path.open('rb') as f:
        f.seek(max(0, min(offset, path.stat().st_size)))
        data = f.read(128 * 1024)
        position = f.tell()
    return {'text': data.decode(errors='replace'), 'offset': position}

@web.get('/api/jobs/{job_id}/files/{name}')
def download(job_id: str, name: str, revision: int | None = None):
    job = store.get(job_id)
    if not job or name not in ARTIFACTS:
        raise HTTPException(404, '文件不存在')
    revision, previous = historical(job, revision)
    if previous and name not in previous['available']:
        raise HTTPException(404, '该轮次没有此已完成产物')
    if not previous and not ready(job, name):
        raise HTTPException(409, '该阶段尚未完成，文件还不能下载')
    path = store.directory(job_id, revision) / ARTIFACTS[name][0]
    if not path.is_file():
        raise HTTPException(404, '文件尚未生成')
    return FileResponse(path, filename=name, media_type='model/gltf-binary' if name.endswith('.glb') else None)

@web.get('/api/system')
def system():
    def read(path, divisor=1):
        try:
            return int(Path(path).read_text()) / divisor
        except (OSError, ValueError):
            return None
    gpu = Path('/sys/class/drm/card0/device')
    temp = next(iter(gpu.glob('hwmon/hwmon*/temp1_input')), None)
    memory = psutil.virtual_memory()
    disk = shutil.disk_usage(store.DATA)
    heartbeat = read(store.DATA / 'heartbeat')
    return {'cpu_percent': psutil.cpu_percent(), 'cpu_count': psutil.cpu_count(), 'memory_percent': memory.percent, 'memory_used': memory.used, 'memory_available': memory.available, 'memory_total': memory.total, 'disk_used': disk.used, 'disk_free': disk.free, 'disk_total': disk.total, 'gpu_percent': read(gpu / 'gpu_busy_percent'), 'gpu_vram_used': read(gpu / 'mem_info_vram_used'), 'gpu_vram_total': read(gpu / 'mem_info_vram_total'), 'gpu_temperature': read(temp, 1000) if temp else None, 'worker_online': heartbeat is not None and time.time() - heartbeat < 15}

@web.get('/')
def index():
    return FileResponse(STATIC / 'index.html')

web.mount('/static', StaticFiles(directory=STATIC), name='static')
app = Guard(web)

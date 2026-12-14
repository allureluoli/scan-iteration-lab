"""Small durable export queue, consumed by the existing single reconstruction worker."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import threading
import time
import zipfile

from . import store

VERSION=1
FILES={'aligned-current.glb':'对齐后当前轮 GLB','aligned-glb-pair.zip':'两轮对齐 GLB 包',
       'aligned-obj-pair.zip':'两轮对齐 OBJ / MTL / 纹理包','verification.json':'Blender 验证报告','alignment.json':'对齐变换报告'}

def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as f:
        while block:=f.read(1024**2):digest.update(block)
    return digest.hexdigest()

def base():
    root=store.DATA/'aligned-exports';root.mkdir(parents=True,exist_ok=True);return root

def directory(export_id):
    if not re.fullmatch(r'[a-f0-9]{32}',export_id):raise ValueError('无效导出编号')
    return base()/export_id

def read(export_id):
    try:return json.loads((directory(export_id)/'task.json').read_text())
    except (OSError,ValueError):return None

def save(task):
    path=directory(task['id'])/'task.json';temporary=path.with_suffix('.tmp')
    task['updated']=time.time();temporary.write_text(json.dumps(task,ensure_ascii=False));temporary.replace(path)

@contextmanager
def locked():
    with (store.DATA/'aligned-exports.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX);yield

def tasks():
    return [t for p in base().glob('*/task.json') if (t:=read(p.parent.name))]

def enqueue(job_id,reference,moving,alignment):
    source={'job_id':job_id,'reference_revision':reference,'moving_revision':moving,'alignment':alignment,
            'reference_glb':str(store.directory(job_id,reference)/'exports/model.glb'),
            'moving_glb':str(store.directory(job_id,moving)/'exports/model.glb')}
    source.update(reference_sha256=sha(source['reference_glb']),moving_sha256=sha(source['moving_glb']))
    export_id=hashlib.sha256(json.dumps([VERSION,source],sort_keys=True).encode()).hexdigest()[:32]
    with locked():
        previous=read(export_id)
        if previous and previous['status'] in {'queued','running','completed'}:return previous
        if sum(t['status'] in {'queued','running'} for t in tasks())+sum(j['status'] in {'queued','running'} for j in store.jobs())>=10:
            raise ValueError('任务队列已满，请稍后导出')
        directory(export_id).mkdir(exist_ok=True)
        task={'id':export_id,'job_id':job_id,'status':'queued','stage':'等待单任务 Worker','created':time.time(),'error':None,'source':source}
        if previous:task['previous_attempts']=previous.get('previous_attempts',[])+[previous.get('attempt')]
        save(task);return task

def claim():
    with locked():
        queued=sorted((t for t in tasks() if t['status']=='queued'),key=lambda t:t['created'])
        if not queued:return None
        task=queued[0];task.update(status='running',stage='准备对齐导出',started=time.time());save(task);return task

def recover():
    with locked():
        for task in tasks():
            if task['status']=='running':
                task.update(status='interrupted',stage='导出已中断',error='Worker重启，请点击重新导出；原模型与本次日志保留');save(task)

def public(task):
    result={k:task.get(k) for k in ['id','job_id','status','stage','error','created','updated','started','finished']}
    result.update(reference_revision=task['source']['reference_revision'],moving_revision=task['source']['moving_revision'])
    prefix=f'/api/jobs/{task["job_id"]}/aligned-exports/{task["id"]}/files/'
    output=directory(task['id'])/'output'
    result['artifacts']=[{'name':name,'label':label,'bytes':(output/name).stat().st_size,'url':prefix+name} for name,label in FILES.items() if task['status']=='completed' and (output/name).is_file()]
    result['log_url']=prefix+'export.log' if task.get('attempt') else None
    return result

def run(task,stop):
    from .engine import terminate
    root=directory(task['id']);attempt='attempt-'+str(time.time_ns());task['attempt']=attempt;work=root/attempt;work.mkdir()
    log_path=work/'export.log';process=None
    try:
        source=task['source']
        for key in ['reference','moving']:
            if sha(source[key+'_glb'])!=source[key+'_sha256']:raise RuntimeError('源模型校验值已变化，请重新核验对齐')
        if stop.is_set():raise InterruptedError('Worker正在停止')
        if shutil.disk_usage(store.DATA).free<10*1024**3:raise RuntimeError('磁盘剩余不足10GiB')
        payload=dict(source,output=str(work/'output'));(work/'payload.json').write_text(json.dumps(payload))
        task.update(stage='Blender导出并逐一重导入验证');save(task)
        args=[os.environ.get('SCANLAB_BLENDER','/opt/3d-scan-lab/blender/blender'),'--background','--factory-startup','--threads','4','--python-exit-code','1','--python',str(Path(__file__).parent/'export_aligned_blender.py'),'--',str(work/'payload.json')]
        with log_path.open('wb') as log:
            process=subprocess.Popen(args,cwd=work,env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='4',MKL_NUM_THREADS='1'),stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
            while process.poll() is None:
                if stop.is_set():raise InterruptedError('Worker正在停止，导出日志已保留')
                if log_path.stat().st_size>20*1024**2:raise RuntimeError('导出日志超过20MiB，已停止')
                if shutil.disk_usage(store.DATA).free<10*1024**3:raise RuntimeError('磁盘剩余不足10GiB，已停止')
                time.sleep(.5)
        if process.returncode:raise RuntimeError(f'Blender导出失败（退出码{process.returncode}），请下载导出日志')
        output=work/'output';report=json.loads((output/'verification.json').read_text())
        if not report.get('complete'):raise RuntimeError('Blender重导入验证未通过')
        reference=f'reference-r{source["reference_revision"]}';moving=f'aligned-r{source["moving_revision"]}-to-r{source["reference_revision"]}'
        for tag in [reference,moving]:
            if not all((output/(tag+suffix)).is_file() for suffix in ['.glb','.obj','.mtl']):raise RuntimeError('导出文件不完整')
            for line in (output/(tag+'.mtl')).read_text().splitlines():
                if line.startswith('map_'):
                    relative=Path(shlex.split(line)[-1])
                    if relative.is_absolute() or not (output/relative).resolve().is_relative_to(output.resolve()) or not (output/relative).is_file():
                        raise RuntimeError('MTL纹理路径不完整或不可移植，未发布文件')
        for key in ['reference','moving']:
            if sha(source[key+'_glb'])!=source[key+'_sha256']:raise RuntimeError('源文件在导出期间变化，未发布结果')
        task.update(stage='打包GLB与OBJ纹理');save(task)
        metadata=['verification.json','alignment.json','README.txt']
        for name,paths in [('aligned-glb-pair.zip',[output/(tag+'.glb') for tag in [reference,moving]]),
                           ('aligned-obj-pair.zip',[output/(tag+suffix) for tag in [reference,moving] for suffix in ['.obj','.mtl']]+list((output/'textures').rglob('*')))]:
            with zipfile.ZipFile(output/name,'w',zipfile.ZIP_DEFLATED) as archive:
                for path in paths+[output/n for n in metadata]:
                    if path.is_file():archive.write(path,path.relative_to(output))
            with zipfile.ZipFile(output/name) as archive:
                if archive.testzip():raise RuntimeError('导出压缩包CRC检查失败')
        shutil.copy2(output/(moving+'.glb'),output/'aligned-current.glb')
        published=root/'output'
        if published.exists():published.rename(root/('uncommitted-output-'+str(time.time_ns())))
        output.rename(published);task.update(status='completed',stage='对齐模型已导出并验证',finished=time.time());save(task)
    except Exception as exc:
        if not log_path.exists():log_path.write_text(str(exc))
        task.update(status='interrupted' if isinstance(exc,InterruptedError) else 'failed',stage='导出未完成',error=str(exc)[:500],finished=time.time());save(task)
    finally:
        if process:terminate(process)

def run_claimed(task,stop):
    pulse=threading.Event()
    def heartbeat():
        while not pulse.wait(3):(store.DATA/'heartbeat').write_text(str(time.time()))
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
    try:
        with (store.DATA/'compute.lock').open('w') as compute:
            fcntl.flock(compute,fcntl.LOCK_EX)
            run(task,stop)
    except Exception as exc:
        task.update(status='failed',stage='无法启动导出',error=str(exc)[:500],finished=time.time());save(task)
    finally:
        pulse.set();thread.join(timeout=4)

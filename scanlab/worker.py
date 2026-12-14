import fcntl
import signal
import threading
import time

from . import store
from . import aligned_jobs
from .engine import ReconstructionEngine, Cancelled, log

def main():
    store.init()
    lock = (store.DATA / 'worker.lock').open('w')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    for job in store.jobs():
        if job['status'] == 'running':
            job.update(status='interrupted', error='Worker 重启，任务已中断，可从成功阶段后重试', finished=time.time(), resources={})
            for stage in job['stages']:
                if stage['status'] == 'running':
                    stage.update(status='interrupted', finished=time.time())
            store.save(job)
    aligned_jobs.recover()
    while not stop.is_set():
        (store.DATA / 'heartbeat').write_text(str(int(time.time())))
        job = store.claim()
        if not job:
            exported = aligned_jobs.claim()
            if exported:aligned_jobs.run_claimed(exported,stop)
            else:stop.wait(1)
            continue
        heartbeat_stop = threading.Event()
        def heartbeat():
            while not heartbeat_stop.wait(3):
                (store.DATA / 'heartbeat').write_text(str(int(time.time())))
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            with (store.DATA / 'compute.lock').open('w') as compute:
                fcntl.flock(compute, fcntl.LOCK_EX)
                ReconstructionEngine(job, stop).execute()
        except Exception as exc:
            state = 'cancelled' if isinstance(exc, Cancelled) else 'interrupted' if isinstance(exc, InterruptedError) else 'failed'
            job.update(status=state, error=str(exc)[:800], finished=time.time(), resources={})
            for stage in job['stages']:
                if stage['status'] == 'running':
                    stage.update(status=state, finished=time.time())
            log(store.directory(job['id']), '\n' + str(exc))
            store.save(job)
        finally:
            heartbeat_stop.set()
            thread.join(timeout=4)
    (store.DATA / 'heartbeat').unlink(missing_ok=True)

if __name__ == '__main__':
    main()

import os
import signal
import subprocess
import sys
import threading
import time

import psutil
import pytest

from scanlab import store
from scanlab.engine import command, Cancelled

def test_cancel_terminates_parent_and_child(uploaded):
    job = store.get(uploaded['id'])
    root = store.directory(job['id'])
    pid_file = root / 'test-child.pid'
    code = 'import subprocess,sys,time,pathlib; p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); pathlib.Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(60)'
    timer = threading.Timer(1.2, lambda: store.cancel_path(job['id']).touch())
    timer.start()
    try:
        with pytest.raises(Cancelled):
            command(job, {'name': 'cancel test', 'started': time.time()}, [sys.executable, '-c', code, str(pid_file)], root, threading.Event())
    finally:
        timer.cancel()
    child = int(pid_file.read_text())
    for _ in range(20):
        if not psutil.pid_exists(child) or psutil.Process(child).status() == psutil.STATUS_ZOMBIE:
            break
        time.sleep(.1)
    assert not psutil.pid_exists(child) or psutil.Process(child).status() == psutil.STATUS_ZOMBIE

def test_worker_restart_marks_running_interrupted(uploaded):
    job = store.get(uploaded['id'])
    job['status'] = 'running'
    job['stages'][0].update(status='running', started=time.time())
    store.save(job)
    process = subprocess.Popen([sys.executable, '-m', 'scanlab.worker'], env=os.environ.copy())
    try:
        for _ in range(80):
            result = store.get(job['id'])
            if result['status'] == 'interrupted':
                break
            time.sleep(.1)
        assert result['status'] == 'interrupted'
        assert result['stages'][0]['status'] == 'interrupted'
    finally:
        process.terminate()
        process.wait(timeout=10)

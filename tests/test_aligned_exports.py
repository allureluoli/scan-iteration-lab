import threading
import pytest
from scanlab import store, aligned_jobs
from scanlab import api as api_module
from test_append import complete, extra

@pytest.fixture
def pair(client,uploaded,monkeypatch):
    job,_=complete(uploaded['id'])
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra()).status_code==202
    current=store.get(job['id']);current['status']='completed'
    for stage in current['stages']:stage['status']='done'
    store.save(current);root=store.directory(job['id']);(root/'exports').mkdir();(root/'exports/model.glb').write_bytes(b'new-model')
    result={'available':True,'reference_revision':1,'moving_revision':2,'moving_to_reference':[[1,0,0,0],[0,1,0,0],[0,0,1,0],[0,0,0,1]]}
    monkeypatch.setattr(api_module,'alignment',lambda *args:result)
    return job['id']

def submit(client,job):
    response=client.post(f'/api/jobs/{job}/aligned-exports',json={'reference':1,'moving':2})
    assert response.status_code==202,response.text
    return response.json()

def test_export_is_deduplicated_and_unpublished_until_complete(client,pair):
    task=submit(client,pair);same=submit(client,pair)
    assert same['id']==task['id'] and task['status']=='queued' and not task['artifacts']
    output=aligned_jobs.directory(task['id'])/'output';output.mkdir();(output/'aligned-current.glb').write_bytes(b'partial')
    url=f'/api/jobs/{pair}/aligned-exports/{task["id"]}/files/aligned-current.glb'
    assert client.get(url).status_code==409
    status=client.get(f'/api/jobs/{pair}/aligned-exports/{task["id"]}').json()
    assert not status['artifacts']

def test_export_auth_origin_paths_and_input_validation(client,pair):
    task=submit(client,pair);prefix=f'/api/jobs/{pair}/aligned-exports/{task["id"]}'
    assert client.get(f'/api/jobs/{"0"*32}/aligned-exports/{task["id"]}').status_code==404
    assert client.get(prefix+'/files/payload.json').status_code==404
    assert client.post(f'/api/jobs/{pair}/aligned-exports',json={'reference':1,'moving':2,'output':'/tmp/escape'}).status_code==422
    assert client.post(f'/api/jobs/{pair}/aligned-exports',json={'reference':1,'moving':2},headers={'Origin':'http://evil.example'}).status_code==403
    client.cookies.clear()
    assert client.get(prefix).status_code==401
    assert client.get(prefix+'/files/aligned-current.glb').status_code==401
    assert client.post(f'/api/jobs/{pair}/aligned-exports',json={'reference':1,'moving':2}).status_code==401

def test_failed_alignment_does_not_enqueue_export(client,pair,monkeypatch):
    monkeypatch.setattr(api_module,'alignment',lambda *args:{'available':False,'reason':'Insufficient common cameras'})
    assert client.post(f'/api/jobs/{pair}/aligned-exports',json={'reference':1,'moving':2}).status_code==422
    assert not aligned_jobs.tasks()

def test_export_claim_restart_and_retry_preserve_logs(client,pair):
    task=submit(client,pair);claimed=aligned_jobs.claim();assert claimed['id']==task['id'] and claimed['status']=='running'
    assert aligned_jobs.claim() is None
    attempt=aligned_jobs.directory(task['id'])/'attempt-test';attempt.mkdir();(attempt/'export.log').write_text('failure evidence')
    claimed['attempt']='attempt-test';aligned_jobs.save(claimed);aligned_jobs.recover()
    assert aligned_jobs.read(task['id'])['status']=='interrupted'
    retried=submit(client,pair);assert retried['id']==task['id'] and retried['status']=='queued'
    assert (attempt/'export.log').read_text()=='failure evidence'

def test_source_changes_fail_without_starting_blender(client,pair,monkeypatch):
    task=submit(client,pair);claimed=aligned_jobs.claim()
    (store.directory(pair)/'exports/model.glb').write_bytes(b'changed')
    monkeypatch.setattr(aligned_jobs.subprocess,'Popen',lambda *a,**kw:pytest.fail('Changed source must not be exported'))
    aligned_jobs.run(claimed,threading.Event())
    failed=aligned_jobs.read(task['id']);assert failed['status']=='failed' and '校验值' in failed['error']
    assert not aligned_jobs.public(failed)['artifacts']
    assert (aligned_jobs.directory(task['id'])/failed['attempt']/'export.log').is_file()

def test_success_exit_without_verified_outputs_is_failure(client,pair,monkeypatch):
    task=submit(client,pair);claimed=aligned_jobs.claim()
    class Process:
        returncode=0
        def poll(self):return 0
    def spawn(args,**kwargs):
        assert args[args.index('--threads')+1]=='4' and '--python-exit-code' in args
        return Process()
    monkeypatch.setattr(aligned_jobs.subprocess,'Popen',spawn)
    aligned_jobs.run(claimed,threading.Event())
    failed=aligned_jobs.read(task['id']);assert failed['status']=='failed'
    assert not (aligned_jobs.directory(task['id'])/'output').exists()
    assert client.get(f'/api/jobs/{pair}/aligned-exports/{task["id"]}/files/aligned-glb-pair.zip').status_code==409

def test_completed_export_range_and_private_log(client,pair):
    task=submit(client,pair);stored=aligned_jobs.read(task['id']);root=aligned_jobs.directory(task['id']);(root/'output').mkdir()
    (root/'output/aligned-current.glb').write_bytes(b'glTF-aligned-file')
    (root/'attempt-test').mkdir();(root/'attempt-test/export.log').write_text('test log')
    stored.update(status='completed',attempt='attempt-test');aligned_jobs.save(stored)
    prefix=f'/api/jobs/{pair}/aligned-exports/{task["id"]}/files/'
    assert client.get(prefix+'aligned-current.glb',headers={'Range':'bytes=0-3'}).status_code==206
    assert client.get(prefix+'export.log').text=='test log'
    client.cookies.clear();assert client.get(prefix+'export.log').status_code==401

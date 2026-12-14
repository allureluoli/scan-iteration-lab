import io
import random

from PIL import Image
from scanlab import store, uploads

def extra(name='new.jpg', color='yellow', noisy=False):
    out=io.BytesIO()
    image=Image.frombytes('RGB',(220,220),random.Random(7).randbytes(220*220*3)) if noisy else Image.new('RGB',(180,180),color)
    image.save(out,format='PNG' if noisy else 'JPEG')
    return [('files',(name,out.getvalue(),'image/png' if noisy else 'image/jpeg'))]

def complete(job_id):
    job=store.get(job_id)
    job['status']='completed';job['started']=10;job['finished']=20
    for stage in job['stages']:stage.update(status='done',started=10,finished=20)
    store.save(job)
    root=store.directory(job_id)
    (root/'exports').mkdir()
    (root/'exports/model.glb').write_bytes(b'old-model-preserved')
    (root/'database.db').write_bytes(b'old-database-must-not-be-reused')
    return job,root

def test_append_one_large_photo_preserves_old_results_and_restarts(client,uploaded):
    job,old=complete(uploaded['id']);original=[(x['file'],(old/'originals'/x['file']).read_bytes()) for x in job['manifest']]
    (old/'thumbnails').mkdir();(old/'thumbnails/0001.jpg').write_bytes(b'old-thumbnail')
    response=client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':'1'},files=extra('new.png',noisy=True))
    assert response.status_code==202,response.text  # >64KiB body must use the upload guard's large request limit.
    new=response.json();assert new['id']==job['id'] and new['revision']==2 and new['photo_count']==4
    assert new['status']=='queued' and all(s['status']=='pending' for s in new['stages'])
    assert not new['artifacts'] and new['history'][0]['downloads']
    stored=store.get(job['id']);assert 'finished' not in stored and 'started' not in stored
    root=store.directory(job['id']);assert root!=old and not (root/'database.db').exists()
    assert not (root/'exports/model.glb').exists() and (old/'exports/model.glb').read_bytes()==b'old-model-preserved'
    for name,data in original:
        assert (root/'originals'/name).read_bytes()==data==(old/'originals'/name).read_bytes()
    assert client.get(f'/api/jobs/{job["id"]}/files/model.glb').status_code==409
    assert client.get(f'/api/jobs/{job["id"]}/photos/1').status_code==404
    assert client.get(f'/api/jobs/{job["id"]}/photos/1?revision=1').content==b'old-thumbnail'
    assert client.get(f'/api/jobs/{job["id"]}/photos/4?revision=1').status_code==404
    old_url=new['history'][0]['downloads'][0]['url']
    assert client.get(old_url,headers={'Range':'bytes=0-2'}).status_code==206
    assert client.get(f'/api/jobs/{job["id"]}/files/model.glb?revision=88').status_code==404
    assert client.get(f'/api/jobs/{job["id"]}/files/dense.ply?revision=1').status_code==404
    client.cookies.clear();assert client.get(old_url).status_code==401

def test_append_duplicate_is_atomic_and_does_not_replace_originals(client,uploaded):
    job,root=complete(uploaded['id']);m=job['manifest'][0];data=(root/'originals'/m['file']).read_bytes()
    response=client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=[('files',('renamed.jpg',data,'image/jpeg'))])
    assert response.status_code==422 and '重复' in response.text
    same=store.get(job['id']);assert same.get('revision',1)==1 and same['status']=='completed'
    assert (root/'originals'/m['file']).read_bytes()==data
    assert not list((root/'revisions').iterdir())

def test_append_rejects_busy_imported_and_stale_requests(client,uploaded):
    job=store.get(uploaded['id'])
    for status in ['queued','running']:
        job['status']=status;store.save(job)
        assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra()).status_code==409
    complete(job['id']);job=store.get(job['id']);job['imported']=True;store.save(job)
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra()).status_code==409
    job.pop('imported');store.save(job)
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':7},files=extra()).status_code==409
    assert client.post(f'/api/jobs/{job["id"]}/photos',files=extra()).status_code==422

def test_append_checks_combined_limit_and_security(client,uploaded,monkeypatch):
    job,root=complete(uploaded['id'])
    monkeypatch.setattr(uploads,'MAX_PHOTOS',3)
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra()).status_code==422
    assert store.get(job['id'])['photo_count']==3
    monkeypatch.setattr(uploads,'MAX_PHOTOS',200)
    monkeypatch.setattr(uploads,'MAX_EXPANDED',sum(x['bytes'] for x in job['manifest'])+10)
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra()).status_code==422
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra(),headers={'Origin':'http://evil.example'}).status_code==403
    client.cookies.clear()
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra()).status_code==401

def test_append_rechecks_state_after_upload_validation(client,uploaded,monkeypatch):
    job,old=complete(uploaded['id'])
    original_ingest=uploads.ingest
    def concurrent_retry(*args,**kwargs):
        result=original_ingest(*args,**kwargs)
        newer=store.get(job['id']);newer['status']='queued';store.save(newer)
        return result
    monkeypatch.setattr(uploads,'ingest',concurrent_retry)
    response=client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra())
    assert response.status_code==409
    assert store.get(job['id']).get('revision',1)==1
    assert (old/'exports/model.glb').read_bytes()==b'old-model-preserved'
    assert not list((old/'revisions').iterdir())

def test_append_twice_keeps_each_revision_and_stale_client_cannot_append(client,uploaded):
    job,old=complete(uploaded['id'])
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra()).status_code==202
    assert client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra(color='purple')).status_code==409
    second=store.get(job['id']);second['status']='failed';store.save(second)
    response=client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':2},files=extra(color='purple'))
    assert response.status_code==202,response.text
    third=response.json();assert third['revision']==3 and third['photo_count']==5 and len(third['history'])==2
    assert (store.directory(job['id'],2)/'originals/0004.jpg').is_file()
    assert (old/'exports/model.glb').is_file()

def test_uncommitted_revision_is_preserved_during_recovery(client,uploaded):
    job,old=complete(uploaded['id'])
    orphan=old/'revisions/0002';orphan.mkdir(parents=True)
    (orphan/'retained.txt').write_text('Interrupted upload evidence')
    response=client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra())
    assert response.status_code==202,response.text
    retained=list((old/'revisions').glob('uncommitted-2-*/retained.txt'))
    assert len(retained)==1 and retained[0].read_text()=='Interrupted upload evidence'
    assert (store.directory(job['id'])/'originals/0004.jpg').is_file()

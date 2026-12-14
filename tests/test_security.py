import io
import json
import zipfile

from fastapi.testclient import TestClient
from scanlab import store
from scanlab.api import app
from conftest import photos

def test_private_api_and_files_require_session(client, uploaded):
    with TestClient(app, base_url='http://localhost') as anonymous:
        assert anonymous.get('/api/jobs').status_code == 401
        assert anonymous.get('/api/docs').status_code == 401
        assert anonymous.get(f'/api/jobs/{uploaded["id"]}/files/model.glb').status_code == 401
    cookie = client.cookies.get('scanlab_session')
    assert cookie
    response = client.post('/api/login', json={'username': 'admin', 'password': 'test-pass'})
    assert 'HttpOnly' in response.headers['set-cookie']
    assert 'SameSite=strict' in response.headers['set-cookie']
    docs = client.get('/api/docs')
    assert docs.status_code == 200 and 'OpenAPI JSON' in docs.text and 'cdn.jsdelivr' not in docs.text

def test_origin_and_csrf_header(client):
    assert client.post('/api/logout', headers={'Origin': 'http://untrusted.example'}).status_code == 403
    client.headers.pop('X-ScanLab-Request')
    assert client.post('/api/logout').status_code == 403

def test_zip_path_traversal_rejected(client, tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('../escaped.jpg', photos()[0][1][1])
    response = client.post('/api/jobs', data={'name': 'bad zip'}, files={'files': ('photos.zip', buffer.getvalue(), 'application/zip')})
    assert response.status_code == 422
    assert '路径' in response.json()['detail']
    assert not (tmp_path / 'escaped.jpg').exists()
    assert not store.jobs()
    assert not list((tmp_path / 'jobs').iterdir())

def test_duplicate_and_fake_images_rejected(client):
    same = photos()[0][1][1]
    duplicate = [('files', (f'{i}.jpg', same, 'image/jpeg')) for i in range(3)]
    response = client.post('/api/jobs', data={'name': 'duplicates'}, files=duplicate)
    assert response.status_code == 422 and '重复' in response.json()['detail']
    response = client.post('/api/jobs', data={'name': 'fake'}, files={'files': ('fake.jpg', b'not an image', 'image/jpeg')})
    assert response.status_code == 422
    assert not store.jobs()

def test_upload_preserves_originals_and_safe_names(client, uploaded):
    job = store.get(uploaded['id'])
    assert job['status'] == 'queued' and job['photo_count'] == 3
    assert [x['file'] for x in job['manifest']] == ['0001.jpg', '0002.jpg', '0003.jpg']
    for item, source in zip(job['manifest'], photos()):
        assert (store.directory(job['id']) / 'originals' / item['file']).read_bytes() == source[1][1]

def test_resource_parameters_bounded(client):
    response = client.post('/api/jobs', data={'name': 'oversubscribe', 'settings': json.dumps({'threads': 64})}, files=photos())
    assert response.status_code == 422
    assert not store.jobs()

def test_whitelisted_files_and_ranges(client, uploaded):
    job = store.get(uploaded['id'])
    exports = store.directory(job['id']) / 'exports'
    exports.mkdir()
    (exports / 'model.glb').write_bytes(b'glTF' + b'x' * 100)
    assert client.get(f'/api/jobs/{job["id"]}/files/model.glb').status_code == 409
    assert not client.get(f'/api/jobs/{job["id"]}').json()['artifacts']
    job['status'] = 'completed'
    job['stages'][10]['status'] = 'done'
    store.save(job)
    response = client.get(f'/api/jobs/{job["id"]}/files/model.glb', headers={'Range': 'bytes=0-3'})
    assert response.status_code == 206 and response.content == b'glTF'
    assert client.get(f'/api/jobs/{job["id"]}/files/passwords.env').status_code == 404

def test_zip_upload_valid_and_raw_paths_not_extracted(client):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for _, (name, data, _) in photos():
            archive.writestr('photos/' + name, data)
    response = client.post('/api/jobs', data={'name': 'zip scan'}, files={'files': ('photos.zip', buffer.getvalue(), 'application/zip')})
    assert response.status_code == 201, response.text
    assert response.json()['photo_count'] == 3
    assert not (store.directory(response.json()['id']) / 'photos').exists()

def test_queued_cancel_is_immediate_and_retry_is_exclusive(client, uploaded):
    job_id = uploaded['id']
    assert client.post(f'/api/jobs/{job_id}/cancel').status_code == 200
    assert store.get(job_id)['status'] == 'cancelled'
    assert store.claim() is None
    assert client.post(f'/api/jobs/{job_id}/retry').status_code == 200
    assert client.post(f'/api/jobs/{job_id}/retry').status_code == 409
    assert 'finished' not in store.claim()

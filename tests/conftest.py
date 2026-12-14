import os
import tempfile

os.environ['SCANLAB_DATA'] = tempfile.mkdtemp(prefix='scanlab-test-bootstrap-')
os.environ['SCANLAB_SESSION_SECRET'] = 'test-session-secret'
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import io
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from scanlab import store, auth

@pytest.fixture
def client(tmp_path, monkeypatch):
    from scanlab.api import app, failures
    monkeypatch.setattr(store, 'DATA', tmp_path)
    monkeypatch.setenv('SCANLAB_DATA', str(tmp_path))
    monkeypatch.setenv('SCANLAB_PASSWORD_HASH', auth.password_hash('test-pass'))
    monkeypatch.setenv('SCANLAB_USERNAME', 'admin')
    store.init()
    failures.clear()
    with TestClient(app, base_url='http://localhost', headers={'X-ScanLab-Request': '1'}) as client:
        response = client.post('/api/login', json={'username': 'admin', 'password': 'test-pass'})
        assert response.status_code == 200
        yield client

def photos():
    result = []
    for index, color in enumerate(['red', 'green', 'blue']):
        out = io.BytesIO()
        Image.new('RGB', (160, 160), color).save(out, format='JPEG')
        result.append(('files', (f'photo-{index}.jpg', out.getvalue(), 'image/jpeg')))
    return result

@pytest.fixture
def uploaded(client):
    response = client.post('/api/jobs', data={'name': 'test object'}, files=photos())
    assert response.status_code == 201, response.text
    return response.json()

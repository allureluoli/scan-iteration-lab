import json
import math
import sqlite3

import cv2
import numpy as np

from scanlab import diagnostics, store

def poses(angles):
    result = []
    for index, angle in enumerate(angles):
        a = math.radians(angle)
        position = [5*math.cos(a), 5*math.sin(a), 1]
        direction = -np.array(position)
        direction /= np.linalg.norm(direction)
        result.append({'file': f'{index+1:04d}.jpg', 'position': position, 'forward': direction.tolist()})
    return result

def test_full_ring_and_missing_sector():
    full = diagnostics.orbit_guidance(poses(range(0,360,15)))
    assert full['available'] and not full['suggestions']
    gap = diagnostics.orbit_guidance(poses(list(range(0,90,15))+list(range(180,360,15))))
    assert gap['available'] and gap['max_gap_degrees'] == 105
    assert len(gap['suggestions']) == 5
    assert all(75 < p['angle_degrees'] < 180 for p in gap['suggestions'])
    for p in gap['suggestions']:
        assert np.allclose(p['target'], [0,0,0], atol=1e-8)
    assert not diagnostics.orbit_guidance(poses(range(0,360,15)), False)['available']

def test_degenerate_cameras_abstain():
    assert not diagnostics.orbit_guidance(poses([0,10,20]))['available']
    parallel = poses(range(0,360,15))
    for p in parallel:
        p['forward'] = [0,0,1]
    assert not diagnostics.orbit_guidance(parallel)['available']

def test_open_arc_does_not_extrapolate_behind_wall():
    partial = diagnostics.orbit_guidance(poses(range(0,151,15)))
    assert partial['available'] and partial['coverage_kind'] == 'partial_arc'
    assert partial['ignored_large_gaps'] == [210.0]
    assert not partial['suggestions']
    gap = diagnostics.orbit_guidance(poses([0,15,30,75,90,105,120,135,150,165,180,195,210]))
    assert gap['ignored_large_gaps'] == [150.0]
    assert len(gap['suggestions']) == 2
    assert all(30<p['angle_degrees']<75 for p in gap['suggestions'])

def test_coordinate_transform_invariance():
    original = poses(list(range(0,90,15))+list(range(180,360,15)))
    r = diagnostics.rotation([.5,.5,.5,.5])
    transformed = []
    for p in original:
        transformed.append(dict(p, position=(r@np.array(p['position'])*7+[20,30,40]).tolist(), forward=(r@p['forward']).tolist()))
    a,b = diagnostics.orbit_guidance(original), diagnostics.orbit_guidance(transformed)
    assert a['max_gap_degrees'] == b['max_gap_degrees']
    assert len(a['suggestions']) == len(b['suggestions'])
    # Coordinate labels may reverse, but every suggested world position must transform correctly.
    expected = [r@np.array(p['position'])*7+[20,30,40] for p in a['suggestions']]
    assert all(min(np.linalg.norm(v-np.array(p['position'])) for p in b['suggestions'])<1e-6 for v in expected)

def test_quality_detects_control_blur_without_deleting():
    grey = np.random.default_rng(42).integers(0,256,(400,400),dtype=np.uint8)
    images = [grey,cv2.GaussianBlur(grey,(31,31),7),np.zeros_like(grey),np.full_like(grey,255)]
    items = [diagnostics.photo_metrics(im) for im in images]
    diagnostics.finish_quality(items)
    assert not items[0]['issues']
    assert any('模糊' in s for s in items[1]['issues'])
    assert any('暗部' in s for s in items[2]['issues'])
    assert any('高亮' in s for s in items[3]['issues'])
    assert len(items) == 4

def test_pose_convention_and_empty_observations(tmp_path):
    p = tmp_path/'images.txt'
    p.write_text('# comment\n7 1 0 0 0 1 2 3 1 0001.jpg\n\n8 1 0 0 0 0 0 2 1 0002.jpg\n0 0 42 1 1 -1\n')
    result = diagnostics.read_poses(p)
    assert result[0]['position'] == [-1,-2,-3]
    assert result[0]['forward'] == [0,0,1]
    assert result[0]['observations'] == 0 and result[1]['observations'] == 1

def test_unregistered_report_uses_database_evidence(tmp_path):
    model=tmp_path/'text';model.mkdir()
    (model/'images.txt').write_text('1 1 0 0 0 0 0 2 1 0001.jpg\n0 0 1\n')
    (model/'points3D.txt').write_text('1 0 0 0 255 0 0 0.1 1 0 2 0\n')
    with sqlite3.connect(tmp_path/'database.db') as db:
        db.executescript('CREATE TABLE images(image_id INTEGER,name TEXT);CREATE TABLE keypoints(image_id INTEGER,rows INTEGER);CREATE TABLE two_view_geometries(pair_id INTEGER,rows INTEGER);')
        db.executemany('INSERT INTO images VALUES(?,?)',[(1,'0001.jpg'),(2,'0002.jpg')])
        db.executemany('INSERT INTO keypoints VALUES(?,?)',[(1,200),(2,25)])
        db.execute('INSERT INTO two_view_geometries VALUES(?,?)',(2147483649,20))
    job={'id':'a'*32,'manifest':[{'original_name':'one.jpg'},{'original_name':'two.jpg'}],'settings':{'scan_type':'object'}}
    result=diagnostics.build_report(tmp_path,job,model)
    assert result['registered']==1 and len(result['unregistered'])==1
    assert result['unregistered'][0]['name']=='two.jpg'
    assert result['unregistered'][0]['features']==25
    assert result['unregistered'][0]['registered_neighbours']==1
    assert json.loads((tmp_path/'diagnostics.json').read_text(encoding='utf-8'))['version']==2

def test_diagnostics_and_thumbnails_are_private(client, uploaded):
    job=store.get(uploaded['id']);root=store.directory(job['id'])
    (root/'thumbnails').mkdir();(root/'thumbnails/0001.jpg').write_bytes(b'jpeg')
    (root/'diagnostics.json').write_text('{}')
    assert client.get(f'/api/jobs/{job["id"]}/photos/1').status_code==404
    job['stages'][0]['status']='done';job['stages'][3]['status']='done';store.save(job)
    assert client.get(f'/api/jobs/{job["id"]}/photos/1').status_code==200
    assert client.get(f'/api/jobs/{job["id"]}/photos/0').status_code==404
    assert client.get(f'/api/jobs/{job["id"]}/files/diagnostics.json').status_code==200
    client.cookies.clear()
    assert client.get(f'/api/jobs/{job["id"]}/photos/1').status_code==401
    assert client.get(f'/api/jobs/{job["id"]}/files/diagnostics.json').status_code==401

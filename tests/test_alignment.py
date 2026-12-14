import json
import struct
import numpy as np
import pytest
from scanlab.alignment import fit_similarity, transform, camera_alignment, glb_positions, model_basis, align_roots

def fixture_cameras(outlier=False):
    rng=np.random.default_rng(9);points=rng.normal(size=(18,3))*3
    rotation=np.array([[0,-1,0],[1,0,0],[0,0,1]],dtype=float)
    matrix=np.eye(4);matrix[:3,:3]=rotation*2.5;matrix[:3,3]=[7,-3,11]
    target=transform(points,matrix)
    if outlier:target[-1]+=[100,80,-70]
    reference=[];moving=[]
    for i,(a,b) in enumerate(zip(points,target)):
        direction=-a/np.linalg.norm(a)
        moving.append({'index':i+1,'position':a.tolist(),'forward':direction.tolist()})
        reference.append({'index':i+1,'position':b.tolist(),'forward':(rotation@direction).tolist()})
    manifest=[{'sha256':str(i)} for i in range(len(points))]
    return {'cameras':reference},{'cameras':moving},manifest,matrix

def test_known_similarity_and_robust_outlier():
    a,b,manifest,expected=fixture_cameras(True)
    matrix,quality=camera_alignment(a,b,manifest)
    assert np.allclose(matrix,expected,atol=1e-7)
    assert quality['inliers']==17 and quality['outliers']==1 and quality['relative_rmse']<1e-8
    assert np.linalg.det(matrix[:3,:3])>0

def test_alignment_checks_image_identity_and_direction():
    a,b,manifest,_=fixture_cameras()
    with pytest.raises(ValueError,match='至少需要4'):
        camera_alignment({'cameras':a['cameras'][:3]},b,manifest)
    for c in b['cameras']:c['forward']=(-np.array(c['forward'])).tolist()
    with pytest.raises(ValueError,match='朝向'):camera_alignment(a,b,manifest)

def test_collinear_or_insufficient_span_refused():
    with pytest.raises(ValueError):fit_similarity([[0,0,0],[1,0,0],[2,0,0]],[[2,0,0],[4,0,0],[6,0,0]])

def write_glb(path, points, matrix):
    binary=np.asarray(points,dtype='<f4').tobytes()
    document={'asset':{'version':'2.0'},'scene':0,'scenes':[{'nodes':[0]}],
              'nodes':[{'mesh':0,'matrix':matrix.flatten(order='F').tolist()}],
              'meshes':[{'primitives':[{'attributes':{'POSITION':0},'mode':0}]}],
              'buffers':[{'byteLength':len(binary)}],'bufferViews':[{'buffer':0,'byteLength':len(binary)}],
              'accessors':[{'bufferView':0,'componentType':5126,'type':'VEC3','count':len(points)}]}
    text=json.dumps(document).encode();text+=b' '*((-len(text))%4)
    body=struct.pack('<II',len(text),0x4E4F534A)+text+struct.pack('<II',len(binary),0x004E4942)+binary
    path.write_bytes(struct.pack('<4sII',b'glTF',2,12+len(body))+body)

def test_export_coordinate_bridge_uses_real_glb_node_matrix(tmp_path):
    points=np.random.default_rng(3).normal(size=(60,3))*[1,2,4]
    matrix=np.array([[2,0,0,10],[0,0,-2,-3],[0,2,0,4],[0,0,0,1]],dtype=float)
    (tmp_path/'mvs').mkdir();(tmp_path/'exports').mkdir()
    with (tmp_path/'mvs/textured.obj').open('w') as f:
        for p in points:f.write('v '+' '.join(map(str,p))+'\n')
    write_glb(tmp_path/'exports/model.glb',points,matrix)
    assert np.allclose(glb_positions(tmp_path/'exports/model.glb'),transform(points,matrix),atol=1e-6)
    bridge,check=model_basis(tmp_path,{'points':points.tolist()})
    assert np.allclose(bridge,matrix,atol=1e-5)
    assert check['relative_export_error']<1e-6 and check['sparse_near_mesh_fraction']==1

def test_glb_malformed_is_not_treated_as_aligned(tmp_path):
    path=tmp_path/'bad.glb';path.write_bytes(b'not a model!')
    with pytest.raises(ValueError):glb_positions(path)

def model_files(root,points,basis,cameras):
    (root/'mvs').mkdir(parents=True);(root/'exports').mkdir()
    (root/'mvs/textured.obj').write_text(''.join('v '+' '.join(map(str,p))+'\n' for p in points))
    write_glb(root/'exports/model.glb',points,basis)
    (root/'diagnostics.json').write_text(json.dumps({'cameras':cameras,'points':points.tolist()}))

def test_full_alignment_composes_both_export_frames(tmp_path):
    reference,moving,manifest,similarity=fixture_cameras()
    points=np.random.default_rng(6).normal(size=(80,3))*[1,2,3]
    a=np.array([[1,0,0,2],[0,0,-1,3],[0,1,0,4],[0,0,0,1]],dtype=float)
    b=np.array([[0,-.7,0,-1],[.7,0,0,5],[0,0,.7,2],[0,0,0,1]],dtype=float)
    model_files(tmp_path/'reference',transform(points,similarity),a,reference['cameras'])
    model_files(tmp_path/'moving',points,b,moving['cameras'])
    result=align_roots(tmp_path/'reference',tmp_path/'moving',manifest)
    expected=a@similarity@np.linalg.inv(b)
    assert result['available'] and np.allclose(result['moving_to_reference'],expected,atol=1e-5)

def test_symmetric_export_frame_is_not_guessed(tmp_path):
    points=np.array([[x,y,z] for x in [-1,0,1] for y in [-1,0,1] for z in [-1,0,1]],dtype=float)
    model_files(tmp_path,points,np.eye(4),[])
    with pytest.raises(ValueError,match='对称歧义'):model_basis(tmp_path,{'points':points.tolist()})

def test_alignment_endpoint_is_private_and_stage_gated(client,uploaded):
    job=uploaded['id']
    assert client.get(f'/api/jobs/{job}/alignment?reference=1&moving=1').status_code==422
    assert client.get(f'/api/jobs/{job}/alignment?reference=1&moving=2').status_code in {404,409}
    client.cookies.clear()
    assert client.get(f'/api/jobs/{job}/alignment?reference=1&moving=2').status_code==401

def test_alignment_endpoint_respects_reconstruction_compute_lock(client,uploaded,monkeypatch):
    import fcntl
    from scanlab import store, alignment
    from test_append import complete, extra
    job,old=complete(uploaded['id'])
    (old/'mvs').mkdir();(old/'mvs/textured.obj').write_text('placeholder')
    (old/'diagnostics.json').write_text('{}')
    response=client.post(f'/api/jobs/{job["id"]}/photos',data={'base_revision':1},files=extra())
    assert response.status_code==202
    current=store.get(job['id']);current['status']='completed'
    for stage in current['stages']:stage['status']='done'
    store.save(current);root=store.directory(job['id'])
    (root/'mvs').mkdir();(root/'exports').mkdir()
    (root/'mvs/textured.obj').write_text('placeholder');(root/'exports/model.glb').write_bytes(b'placeholder');(root/'diagnostics.json').write_text('{}')
    monkeypatch.setattr(alignment,'align_roots',lambda *args:pytest.fail('Alignment must not run while reconstruction holds the lock'))
    with (store.DATA/'compute.lock').open('w') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        assert client.get(f'/api/jobs/{job["id"]}/alignment?reference=1&moving=2').status_code==409

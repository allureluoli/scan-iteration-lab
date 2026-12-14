"""Executed by the existing portable Blender; validates coordinates before publication."""
import bpy
import itertools
import json
import math
from pathlib import Path
import sys
import numpy as np
from mathutils import Matrix

sys.path.insert(0,str(Path(__file__).resolve().parent))
from glb_geometry import glb_positions, transform

payload=json.loads(Path(sys.argv[sys.argv.index('--')+1]).read_text())
out=Path(payload['output']);out.mkdir(parents=True,exist_ok=True)

def meshes(objects):return [o for o in objects if o.type=='MESH']
def points(objects):return np.array([tuple(o.matrix_world@v.co) for o in meshes(objects) for v in o.data.vertices],dtype=float)
def triangles(objects):return sum(max(1,len(p.vertices)-2) for o in meshes(objects) for p in o.data.polygons)
def nearest(source,target):
    target=np.unique(target,axis=0)
    source=source[np.linspace(0,len(source)-1,min(400,len(source)),dtype=int)]
    result=[]
    for start in range(0,len(source),16):
        delta=source[start:start+16,None,:]-target[None,:,:]
        result.extend(np.sqrt(np.sum(delta*delta,axis=2).min(axis=1)).tolist())
    return float(np.percentile(result,99))
def check_geometry(expected,actual):
    span=float(np.linalg.norm(expected.max(0)-expected.min(0)))
    error=max(nearest(expected,actual),nearest(actual,expected))
    if not np.isfinite(error) or error>max(1e-6,span*5e-5):raise RuntimeError(f'Coordinate verification failed: {error} / span {span}')
    return {'p99_bidirectional_error':error,'span':span,'relative_error':error/max(span,1e-9)}
def basis(source,target):
    span=np.linalg.norm(target.max(0)-target.min(0));scale=span/np.linalg.norm(source.max(0)-source.min(0));candidates=[]
    for p in itertools.permutations(range(3)):
        for signs in itertools.product([-1,1],repeat=3):
            r=np.eye(3)[list(p)]*np.array(signs)[:,None]
            if np.linalg.det(r)<0:continue
            mapped=source@(r*scale).T
            if np.max(abs((mapped.max(0)-mapped.min(0))-(target.max(0)-target.min(0))))>span*1e-4:continue
            m=np.eye(4);m[:3,:3]=r*scale;m[:3,3]=(target.min(0)+target.max(0)-mapped.min(0)-mapped.max(0))/2
            candidates.append((nearest(transform(source,m),target),m))
    candidates.sort(key=lambda v:v[0])
    if not candidates or candidates[0][0]>max(1e-6,span*1e-4):raise RuntimeError('Cannot verify GLB to Blender import coordinates')
    if len(candidates)>1 and candidates[1][0]<=max(candidates[0][0]*5,span*1e-5):raise RuntimeError('Ambiguous Blender import coordinate basis')
    return candidates[0][1]
def import_glb(path):
    before=set(bpy.data.objects);bpy.ops.import_scene.gltf(filepath=str(path));return list(set(bpy.data.objects)-before)
def select(objects):
    bpy.ops.object.select_all(action='DESELECT')
    for o in objects:o.select_set(True)
    bpy.context.view_layer.objects.active=meshes(objects)[0]
def textures(objects,tag):
    images=set()
    for o in meshes(objects):
        if not o.data.uv_layers:raise RuntimeError('Export mesh has no UV coordinates')
        for material in o.data.materials:
            if material and material.use_nodes:
                images.update(n.image for n in material.node_tree.nodes if n.type=='TEX_IMAGE' and n.image)
    if not images:raise RuntimeError('No texture images loaded')
    directory=out/'textures'/tag;directory.mkdir(parents=True,exist_ok=True)
    for index,image in enumerate(sorted(images,key=lambda i:i.name)):
        if min(image.size)<=0:raise RuntimeError('Unloaded texture image')
        target=directory/f'texture-{index+1:03d}.png'
        image.filepath_raw=str(target);image.file_format='PNG';image.save()
        if image.packed_file:image.unpack(method='REMOVE')
        image.filepath=str(target);image.reload()
    return len(images)

bpy.ops.wm.read_factory_settings(use_empty=True)
reference_raw=glb_positions(payload['reference_glb']);moving_raw=glb_positions(payload['moving_glb'])
reference=import_glb(payload['reference_glb']);reference_basis=basis(reference_raw,points(reference))
moving=import_glb(payload['moving_glb']);moving_basis=basis(moving_raw,points(moving))
matrix=np.array(payload['alignment']['moving_to_reference'],dtype=float)
blender_matrix=Matrix((reference_basis@matrix@np.linalg.inv(moving_basis)).tolist())
members=set(moving)
for o in moving:
    if o.parent not in members:o.matrix_world=blender_matrix@o.matrix_world
bpy.context.view_layer.update()
expected_reference=reference_raw;expected_moving=transform(moving_raw,matrix)
check_geometry(transform(expected_reference,reference_basis),points(reference))
applied=check_geometry(transform(expected_moving,reference_basis),points(moving))
tags=[f'reference-r{payload["reference_revision"]}',f'aligned-r{payload["moving_revision"]}-to-r{payload["reference_revision"]}']
counts=[triangles(reference),triangles(moving)];image_counts=[]
for objects,tag in zip([reference,moving],tags):
    for o in objects:o.name=tag+'_'+o.name
    image_counts.append(textures(objects,tag));select(objects)
    bpy.ops.export_scene.gltf(filepath=str(out/(tag+'.glb')),export_format='GLB',use_selection=True)
    bpy.ops.wm.obj_export(filepath=str(out/(tag+'.obj')),export_selected_objects=True,export_materials=True,path_mode='RELATIVE')
report={'complete':False,'blender_version':bpy.app.version_string,'reference_revision':payload['reference_revision'],'moving_revision':payload['moving_revision'],
        'import_basis_reference':reference_basis.tolist(),'import_basis_moving':moving_basis.tolist(),'applied_in_blender':applied,'exports':{}}
for tag,expected in zip(tags,[expected_reference,expected_moving]):
    report['exports'][tag]={'glb_coordinates':check_geometry(expected,glb_positions(out/(tag+'.glb')))}
for index,(tag,expected) in enumerate(zip(tags,[expected_reference,expected_moving])):
    for extension in ['glb','obj']:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if extension=='glb':objects=import_glb(out/(tag+'.glb'))
        else:
            bpy.ops.wm.obj_import(filepath=str(out/(tag+'.obj')));objects=list(bpy.context.scene.objects)
        coordinates=check_geometry(transform(expected,reference_basis),points(objects))
        if triangles(objects)!=counts[index]:raise RuntimeError('Triangle count changed during reimport')
        if not all(o.data.uv_layers for o in meshes(objects)):raise RuntimeError('UV lost during reimport')
        images=[i for i in bpy.data.images if i.source=='FILE' or i.packed_file]
        if len(images)<image_counts[index] or not all(min(i.size)>0 for i in images):raise RuntimeError('Texture lost during reimport')
        report['exports'][tag][extension+'_blender_reimport']={'triangles':counts[index],'uv_present':True,'textures_loaded':len(images),'coordinates':coordinates}
report['complete']=True
(out/'verification.json').write_text(json.dumps(report,indent=2))
(out/'alignment.json').write_text(json.dumps(payload['alignment'],ensure_ascii=False,indent=2))
(out/'README.txt').write_text('Both models share the reference round coordinate frame. Import both GLBs together, or both OBJs with the same default axis settings. OBJ packages include MTL and relative texture paths. Alignment is a similarity transform only, not a shape correction or millimetre accuracy claim. Original models were preserved.\n')
print('ALIGNED_EXPORT_VALIDATED',json.dumps(report),flush=True)

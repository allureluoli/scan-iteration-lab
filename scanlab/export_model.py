import bpy,bmesh,sys,json,math
from pathlib import Path
from mathutils import Vector
import numpy as np
args=sys.argv[sys.argv.index('--')+1:]
source=Path(args[0]).resolve();out=Path(args[1]).resolve();out.mkdir(parents=True,exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.obj_import(filepath=str(source))
meshes=[o for o in bpy.context.scene.objects if o.type=='MESH']
if not meshes:raise RuntimeError('OBJ imported no meshes')
all_vertices=[];reports=[]
for obj in meshes:
 mesh=obj.data;bm=bmesh.new();bm.from_mesh(mesh)
 parent=list(range(len(mesh.vertices)))
 def find(x):
  while parent[x]!=x:parent[x]=parent[parent[x]];x=parent[x]
  return x
 for edge in mesh.edges:
  a,b=edge.vertices;ra,rb=find(a),find(b)
  if ra!=rb:parent[rb]=ra
 components={}
 for poly in mesh.polygons:
  root=find(poly.vertices[0]);components[root]=components.get(root,0)+max(1,len(poly.vertices)-2)
 vertices=[tuple(obj.matrix_world@v.co) for v in mesh.vertices];all_vertices.extend(vertices)
 reports.append({'name':obj.name,'vertices':len(mesh.vertices),'polygons':len(mesh.polygons),'triangles':sum(max(1,len(p.vertices)-2) for p in mesh.polygons),'boundary_edges':sum(e.is_boundary for e in bm.edges),'nonmanifold_edges':sum(not e.is_manifold for e in bm.edges),'loose_edges':sum(not e.link_faces for e in bm.edges),'connected_face_components':len(components),'largest_component_triangle_ratio':max(components.values(),default=0)/max(1,sum(components.values())),'uv_layers':len(mesh.uv_layers),'materials':len(mesh.materials),'degenerate_faces':sum(p.area<1e-12 for p in mesh.polygons)})
 bm.free()
xyz=np.asarray(all_vertices,dtype=float)
if not np.isfinite(xyz).all():raise RuntimeError('Nonfinite geometry')
images=[{'name':im.name,'path':bpy.path.abspath(im.filepath),'size':list(im.size),'exists':Path(bpy.path.abspath(im.filepath)).is_file()} for im in bpy.data.images if im.source=='FILE']
report={'source':str(source),'blender_version':bpy.app.version_string,'scale_calibrated':False,'meshes':reports,'textures':images,'bounds_min':xyz.min(0).tolist(),'bounds_max':xyz.max(0).tolist()}
if not images or not all(i['exists'] and min(i['size'])>0 for i in images):raise RuntimeError('Missing or unloaded texture images')
if not all(m['uv_layers']>0 for m in reports):raise RuntimeError('Mesh missing UV coordinates')
import shutil
texture_dir=out/'textures';texture_dir.mkdir(exist_ok=True)
for im in bpy.data.images:
 if im.source=='FILE':
  original=Path(bpy.path.abspath(im.filepath));target=texture_dir/original.name
  if original.resolve()!=target.resolve():shutil.copy2(original,target)
  im.filepath=str(target)
report['bundled_texture_files']=[str(p) for p in texture_dir.iterdir() if p.is_file()]
for obj in meshes:obj.select_set(True)
bpy.context.view_layer.objects.active=meshes[0]
bpy.ops.wm.obj_export(filepath=str(out/'model.obj'),export_selected_objects=True,export_materials=True)
bpy.ops.export_scene.gltf(filepath=str(out/'model.glb'),export_format='GLB',use_selection=True)
original_triangles=sum(m['triangles'] for m in reports)
bpy.ops.wm.read_factory_settings(use_empty=True);bpy.ops.import_scene.gltf(filepath=str(out/'model.glb'))
loaded=[o for o in bpy.context.scene.objects if o.type=='MESH'];triangles=sum(max(1,len(p.vertices)-2) for o in loaded for p in o.data.polygons)
report['glb_reimport']={'mesh_objects':len(loaded),'triangles':triangles,'matches_source_triangle_count':triangles==original_triangles,'uv_layers_present':all(len(o.data.uv_layers)>0 for o in loaded),'textures_loaded':len([i for i in bpy.data.images if i.size[0]>0])}
if not loaded or triangles!=original_triangles:raise RuntimeError('GLB reimport geometry mismatch')
(out/'report.json').write_text(json.dumps(report,indent=2));print('BLENDER_EXPORT_COMPLETE',json.dumps(report),flush=True)

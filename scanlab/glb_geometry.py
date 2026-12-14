import json
import struct
from pathlib import Path
import numpy as np

def transform(points, matrix):
    return np.asarray(points)@matrix[:3,:3].T+matrix[:3,3]

def glb_positions(path):
    data=Path(path).read_bytes()
    if len(data)<20:raise ValueError('GLB数据截断')
    if struct.unpack('<4sII',data[:12])!=(b'glTF',2,len(data)):raise ValueError('GLB头无效')
    offset=12;document=None;binary=None
    while offset<len(data):
        if offset+8>len(data):raise ValueError('GLB分块截断')
        length,kind=struct.unpack_from('<II',data,offset);offset+=8
        if offset+length>len(data):raise ValueError('GLB分块长度无效')
        chunk=data[offset:offset+length];offset+=length
        if kind==0x4E4F534A:document=json.loads(chunk)
        elif kind==0x004E4942:binary=chunk
    if not document or binary is None:raise ValueError('缺少GLB几何')
    def accessor(index):
        spec=document['accessors'][index]
        if spec['componentType']!=5126 or spec['type']!='VEC3' or 'sparse' in spec:raise ValueError('不支持此GLB坐标编码')
        view=document['bufferViews'][spec['bufferView']]
        if view.get('buffer',0)!=0:raise ValueError('坐标未内嵌')
        start=view.get('byteOffset',0)+spec.get('byteOffset',0);stride=view.get('byteStride',12)
        return np.ndarray((spec['count'],3),dtype='<f4',buffer=binary,offset=start,strides=(stride,4)).astype(float)
    def local(node):
        if 'matrix' in node:return np.array(node['matrix']).reshape(4,4,order='F')
        x,y,z,w=node.get('rotation',[0,0,0,1])
        rotation=np.array([[1-2*y*y-2*z*z,2*x*y-2*w*z,2*x*z+2*w*y],
                           [2*x*y+2*w*z,1-2*x*x-2*z*z,2*y*z-2*w*x],
                           [2*x*z-2*w*y,2*y*z+2*w*x,1-2*x*x-2*y*y]])
        matrix=np.eye(4);matrix[:3,:3]=rotation@np.diag(node.get('scale',[1,1,1]));matrix[:3,3]=node.get('translation',[0,0,0])
        return matrix
    arrays=[]
    def visit(index,parent,trail):
        if index in trail:raise ValueError('GLB节点循环')
        node=document['nodes'][index];matrix=parent@local(node)
        if 'skin' in node:raise ValueError('不支持蒙皮模型坐标')
        if 'mesh' in node:
            for primitive in document['meshes'][node['mesh']]['primitives']:
                if 'targets' in primitive:raise ValueError('不支持变形目标')
                arrays.append(transform(accessor(primitive['attributes']['POSITION']),matrix))
        for child in node.get('children',[]):visit(child,matrix,trail|{index})
    for index in document['scenes'][document.get('scene',0)]['nodes']:visit(index,np.eye(4),set())
    if not arrays:raise ValueError('GLB没有顶点')
    points=np.concatenate(arrays)
    if not np.isfinite(points).all():raise ValueError('GLB包含非有限坐标')
    return points


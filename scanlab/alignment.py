"""Similarity alignment from unchanged original-image identities; never warps a mesh."""
import itertools
import json
import math
import os
from pathlib import Path

os.environ['OPENBLAS_NUM_THREADS'] = '1'
import cv2
import numpy as np

cv2.setNumThreads(1)
from .glb_geometry import glb_positions

VERSION = 1

def fit_similarity(source, target):
    source, target = np.asarray(source, dtype=float), np.asarray(target, dtype=float)
    a, b = source.mean(0), target.mean(0)
    x, y = source-a, target-b
    singular = np.linalg.svd(x, compute_uv=False)
    if len(source)<3 or singular[1] < max(singular[0],1e-12)*.005:
        raise ValueError('共同机位近乎共线，无法稳定确定三维旋转')
    u, d, vt = np.linalg.svd(y.T@x / len(x))
    sign = np.ones(3);sign[-1] = 1 if np.linalg.det(u@vt)>0 else -1
    r = (u*sign)@vt
    scale = float(np.dot(d,sign) / np.mean(np.sum(x*x,axis=1)))
    if not np.isfinite(scale) or scale<=0:
        raise ValueError('无有效正尺度变换')
    matrix=np.eye(4);matrix[:3,:3]=scale*r;matrix[:3,3]=b-scale*r@a
    return matrix

def transform(points, matrix):
    return np.asarray(points)@matrix[:3,:3].T+matrix[:3,3]

def camera_alignment(reference, moving, manifest):
    def cameras(report):
        found={}
        for camera in report.get('cameras',[]):
            i=camera.get('index')
            if isinstance(i,int) and 1<=i<=len(manifest):
                digest=manifest[i-1]['sha256']
                if digest in found:raise ValueError('共同原图身份重复')
                found[digest]=camera
        return found
    a,b=cameras(reference),cameras(moving)
    keys=sorted(a.keys()&b.keys())
    if len(keys)<4:raise ValueError('至少需要4张相同原图在两轮中都成功注册')
    target=np.array([a[k]['position'] for k in keys],dtype=float)
    source=np.array([b[k]['position'] for k in keys],dtype=float)
    if not np.isfinite(target).all() or not np.isfinite(source).all():raise ValueError('机位包含非有限数值')
    baseline=float(np.median(np.linalg.norm(target-np.median(target,axis=0),axis=1)))
    if baseline<1e-8:raise ValueError('相机跨度不足')
    tolerance=baseline*.03;best=None
    rng=np.random.default_rng(0)
    samples=[np.arange(len(keys))]+[rng.choice(len(keys),3,replace=False) for _ in range(128)]
    for indices in samples:
        try:matrix=fit_similarity(source[indices],target[indices])
        except ValueError:continue
        errors=np.linalg.norm(transform(source,matrix)-target,axis=1)
        inliers=errors<=tolerance
        rank=(int(inliers.sum()),-float(np.median(errors)))
        if best is None or rank>best[0]:best=(rank,inliers)
    if best is None or best[1].sum()<max(4,math.ceil(len(keys)*.6)):
        raise ValueError('共同机位不满足一致的相似变换，暂不自动对齐')
    inliers=best[1]
    matrix=fit_similarity(source[inliers],target[inliers])
    errors=np.linalg.norm(transform(source,matrix)-target,axis=1)
    scale=float(np.cbrt(np.linalg.det(matrix[:3,:3])));rotation=matrix[:3,:3]/scale
    da=np.array([a[k]['forward'] for k in keys],dtype=float)
    db=np.array([b[k]['forward'] for k in keys],dtype=float)@rotation.T
    da/=np.linalg.norm(da,axis=1)[:,None];db/=np.linalg.norm(db,axis=1)[:,None]
    angles=np.degrees(np.arccos(np.clip(np.sum(da*db,axis=1),-1,1)))
    rmse=float(np.sqrt(np.mean(errors[inliers]**2)))
    if not np.isfinite(angles).all() or rmse/baseline>.03 or np.median(angles[inliers])>10 or np.percentile(angles[inliers],90)>20:
        raise ValueError('机位位置或拍摄朝向误差过大，暂不自动对齐')
    return matrix,{'common_cameras':len(keys),'inliers':int(inliers.sum()),'outliers':int((~inliers).sum()),
                   'scale':scale,'rmse':rmse,'relative_rmse':rmse/baseline,'camera_span':baseline,
                   'median_direction_error_degrees':float(np.median(angles[inliers])),
                   'max_inlier_error':float(errors[inliers].max()),'identity':'原图SHA256与注册机位，不按文件名或网格外形猜测'}

def nearest_distances(index, points):
    _,distances=index.knnSearch(np.ascontiguousarray(points,dtype=np.float32),1,params={'checks':128})
    return np.sqrt(np.maximum(distances[:,0],0))

def model_basis(root, diagnostic):
    source=Path(root)/'mvs/textured.obj';glb=Path(root)/'exports/model.glb'
    if source.stat().st_size>64*1024**2 or glb.stat().st_size>64*1024**2:
        raise ValueError('模型超过当前64MiB自动坐标核验上限')
    vertices=[]
    with source.open() as stream:
        for line in stream:
            if line.startswith('v '):vertices.append([float(x) for x in line.split()[1:4]])
    vertices=np.asarray(vertices,dtype=float);output=glb_positions(glb)
    if len(vertices)<4 or not np.isfinite(vertices).all():raise ValueError('OBJ几何不足')
    span=float(np.linalg.norm(output.max(0)-output.min(0)))
    source_span=float(np.linalg.norm(vertices.max(0)-vertices.min(0)))
    if min(span,source_span)<1e-8:raise ValueError('网格跨度不足')
    scale=span/source_span
    sample=vertices[np.linspace(0,len(vertices)-1,min(1500,len(vertices)),dtype=int)]
    index=cv2.flann_Index(np.ascontiguousarray(output,dtype=np.float32),{'algorithm':1,'trees':4})
    candidates=[]
    for permutation in itertools.permutations(range(3)):
        for signs in itertools.product([-1,1],repeat=3):
            rotation=np.eye(3)[list(permutation)]*np.array(signs)[:,None]
            if np.linalg.det(rotation)<0:continue
            mapped=vertices@(scale*rotation).T
            translation=(output.min(0)+output.max(0)-mapped.min(0)-mapped.max(0))/2
            if np.max(np.abs((mapped.max(0)-mapped.min(0))-(output.max(0)-output.min(0))))>span*1e-4:continue
            matrix=np.eye(4);matrix[:3,:3]=scale*rotation;matrix[:3,3]=translation
            error=float(np.percentile(nearest_distances(index,transform(sample,matrix)),99))
            candidates.append((error,matrix))
    candidates.sort(key=lambda x:x[0])
    if not candidates or candidates[0][0]>span*1e-4:raise ValueError('无法验证OBJ到GLB的导出坐标转换')
    if len(candidates)>1 and candidates[1][0]<=max(candidates[0][0]*5,span*1e-5):raise ValueError('导出坐标存在对称歧义，暂不自动对齐')
    # Check that OpenMVS's OBJ stayed in the sparse-model frame before bridging to GLB.
    sparse=np.array([p[:3] for p in diagnostic.get('points',[])],dtype=float)
    if len(sparse)<20:raise ValueError('稀疏点不足以核验重建与网格坐标')
    mesh_index=cv2.flann_Index(np.ascontiguousarray(vertices,dtype=np.float32),{'algorithm':1,'trees':4})
    fraction=float((nearest_distances(mesh_index,sparse)<source_span*.05).mean())
    if fraction<.5:raise ValueError('稀疏点与网格坐标不一致，暂不自动对齐')
    return candidates[0][1],{'sampled_vertices':len(sample),'export_coordinate_error':candidates[0][0],
                             'relative_export_error':candidates[0][0]/span,'sparse_near_mesh_fraction':fraction}

def align_roots(reference_root,moving_root,manifest):
    reference=json.loads((Path(reference_root)/'diagnostics.json').read_text())
    moving=json.loads((Path(moving_root)/'diagnostics.json').read_text())
    camera_matrix,quality=camera_alignment(reference,moving,manifest)
    reference_basis,reference_check=model_basis(reference_root,reference)
    moving_basis,moving_check=model_basis(moving_root,moving)
    result=reference_basis@camera_matrix@np.linalg.inv(moving_basis)
    return {'available':True,'version':VERSION,'method':'共同原图机位的稳健Sim(3)，经实际OBJ/GLB坐标核验',
            'moving_to_reference':result.tolist(),'quality':quality,'coordinate_checks':{'reference':reference_check,'moving':moving_check},
            'limits':'只作旋转、平移和统一尺度对齐；不会补洞或变形。误差为未标定重建单位，不能当作毫米精度或形变测量。'}

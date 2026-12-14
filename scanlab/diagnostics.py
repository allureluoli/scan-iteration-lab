"""Explainable capture heuristics. No claim of surface completeness or metric scale."""
import json
import math
import sqlite3
from pathlib import Path

import cv2
import numpy as np

VERSION = 2

def publish(path, value):
    path = Path(path)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temporary.replace(path)

def photo_metrics(grey):
    h, w = grey.shape
    crop = grey[h//4:3*h//4, w//4:3*w//4]
    return {'blur_score': round(float(cv2.Laplacian(grey, cv2.CV_64F).var()), 2),
            'center_blur_score': round(float(cv2.Laplacian(crop, cv2.CV_64F).var()), 2),
            'dark_fraction': round(float((grey < 15).mean()), 3),
            'bright_fraction': round(float((grey > 245).mean()), 3)}

def finish_quality(items):
    median = float(np.median([x['blur_score'] for x in items]))
    for item in items:
        issues = []
        if item['blur_score'] < 35 or (item['blur_score'] < median * .25 and item['blur_score'] < 150):
            issues.append('可能模糊或缺少纹理：检查对焦后重拍')
        if item.get('center_blur_score', item['blur_score']) < 25:
            issues.append('画面中央细节少：检查主体对焦；纯色表面也会低分')
        if item['dark_fraction'] > .6:
            issues.append('大面积暗部：检查欠曝或深色背景')
        if item['bright_fraction'] > .6:
            issues.append('大面积高亮：检查过曝或浅色背景')
        item['issues'] = issues
    return {'version': VERSION, 'median_blur_score': round(median, 2),
            'method': '长边800像素灰度图的拉普拉斯方差，含中央区域；绝对阈值结合组内中位数。',
            'limitations': '全图/中央区域不是主体分割；低纹理、背景和分辨率会影响评分。提示不自动剔除照片。'}

def rotation(q):
    w, x, y, z = np.array(q) / np.linalg.norm(q)
    return np.array([[1-2*y*y-2*z*z, 2*x*y-2*w*z, 2*x*z+2*w*y],
                     [2*x*y+2*w*z, 1-2*x*x-2*z*z, 2*y*z-2*w*x],
                     [2*x*z-2*w*y, 2*y*z+2*w*x, 1-2*x*x-2*y*y]])

def read_poses(path):
    poses = []
    with Path(path).open(encoding='utf-8') as stream:
        for line in stream:
            if not line.strip() or line.startswith('#'):
                continue
            fields = line.split(maxsplit=9)
            r = rotation([float(x) for x in fields[1:5]])
            center = -r.T @ np.array([float(x) for x in fields[5:8]])
            observations = next(stream, '').split()
            poses.append({'image_id': int(fields[0]), 'file': fields[9].strip(),
                          'position': center.tolist(), 'forward': (r.T @ [0, 0, 1]).tolist(),
                          'observations': sum(int(observations[i]) >= 0 for i in range(2, len(observations), 3))})
    return poses

def orbit_guidance(poses, enabled=True):
    result = {'available': False, 'confidence': 'insufficient', 'suggestions': [],
              'scope': '只估计同一拍摄环上的角度空缺，不判断顶部、底部或真实表面缺失。'}
    if not enabled:
        return dict(result, reason='补拍箭头要求物体场景，且上传时确认物体静止、绕物拍摄。转盘或不确定方式只显示相机，不推断真实补拍机位。')
    if len(poses) < 6:
        return dict(result, reason='少于6个已注册机位，无法可靠估计拍摄环。')
    c = np.array([p['position'] for p in poses], dtype=float)
    d = np.array([p['forward'] for p in poses], dtype=float)
    d /= np.linalg.norm(d, axis=1)[:, None]
    projectors = np.eye(3)[None, :, :] - d[:, :, None] * d[:, None, :]
    a = projectors.sum(axis=0)
    if np.linalg.cond(a) > 100:
        return dict(result, reason='拍摄方向近乎平行，无法稳定估计物体中心。')
    target = np.linalg.solve(a, np.einsum('nij,nj->i', projectors, c))
    vectors = c - target
    radius = float(np.median(np.linalg.norm(vectors, axis=1)))
    if radius < 1e-8:
        return dict(result, reason='相机基线过小。')
    values, axes = np.linalg.eigh(np.cov(c.T))
    residual = float(np.median(np.linalg.norm(np.cross(target-c, d), axis=1)) / radius)
    facing = np.sum(d*(target-c), axis=1) > 0
    if values[1] / max(values[2], 1e-12) < .12 or values[0] / max(values[1], 1e-12) > .55 or residual > .45 or facing.mean() < .8:
        return dict(result, reason='机位不构成清晰绕拍环或朝向不汇聚；可能是多高度、局部拍摄、背景干扰。保留相机显示，暂不给方向箭头。', convergence_residual=round(residual, 3))
    normal = axes[:, 0]
    if normal[np.argmax(abs(normal))] < 0:
        normal = -normal
    x = vectors[0] - normal * np.dot(vectors[0], normal)
    x /= np.linalg.norm(x)
    y = np.cross(normal, x)
    angles = np.mod(np.arctan2(vectors@y, vectors@x), 2*math.pi)
    order = np.argsort(angles)
    radial = float(np.median(np.sqrt((vectors@x)**2+(vectors@y)**2)))
    height = float(np.median(vectors@normal))
    gaps, suggestions, skipped = [], [], []
    for k, left in enumerate(order):
        right = order[(k+1) % len(order)]
        gap = float((angles[right]-angles[left]) % (2*math.pi))
        if k == len(order)-1 and gap < 1e-10:
            gap = 2*math.pi
        degrees = math.degrees(gap)
        gaps.append(degrees)
        if degrees > 120:
            skipped.append(round(degrees, 1))
            continue  # Large unseen sides may be a wall or an intentionally open capture arc.
        if degrees <= 35:
            continue
        count = min(12, max(1, math.ceil(degrees/20)-1))
        for step in range(1, count+1):
            angle = angles[left] + gap*step/(count+1)
            pos = target + normal*height + radial*(x*math.cos(angle)+y*math.sin(angle))
            suggestions.append({'id': len(suggestions)+1, 'position': pos.tolist(), 'target': target.tolist(),
                                'between': [poses[left].get('name', poses[left]['file']), poses[right].get('name', poses[right]['file'])],
                                'gap_degrees': round(degrees, 1), 'angle_degrees': round(math.degrees(angle) % 360, 1),
                                'confidence': 'medium', 'reason': f'相邻已注册机位间隔 {degrees:.1f}°，大于35°经验阈值；沿该间隔均匀补拍，镜头朝向估计中心。'})
    return dict(result, available=True, confidence='medium', target=target.tolist(), radius=radius,
                coverage_kind='partial_arc' if skipped else 'ring', ignored_large_gaps=skipped,
                convergence_residual=round(residual, 3), max_gap_degrees=round(max(gaps), 1),
                suggestions=suggestions, reason=('拍摄只覆盖局部弧段；大于120°的未知侧可能是墙面、遮挡或不可绕拍区域，不向该侧外推机位。只分析已有范围内的间隔。' if skipped else '按已注册机位拟合拍摄环；目标是拍摄方向汇聚中心，不保证就是物体几何中心。'),
                advice='黄色箭头为已有拍摄范围内的建议机位及朝向；保持相邻照片充分重叠。' if suggestions else '已有拍摄范围内未发现需要插入机位的大间隔；不代表未知侧、顶部、底部或几何完整。')

def build_report(root, job, text_model):
    root = Path(root)
    poses = read_poses(Path(text_model)/'images.txt')
    if not poses:
        raise ValueError('没有可读取的相机位姿')
    names = {f'{i+1:04d}.jpg': (i+1, m['original_name']) for i, m in enumerate(job['manifest'])}
    registered = {p['file'] for p in poses}
    for p in poses:
        p['index'], p['name'] = names.get(p['file'], (None, p['file']))
    db = root/'database.db'
    features, neighbours = {}, {}
    with sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True) as con:
        images = dict(con.execute('SELECT image_id,name FROM images'))
        for image_id, count in con.execute('SELECT image_id,rows FROM keypoints'):
            features[images[image_id]] = count
        for pair, count in con.execute('SELECT pair_id,rows FROM two_view_geometries WHERE rows>=15'):
            first, second = pair//2147483647, pair%2147483647
            for source, other in [(first,second),(second,first)]:
                if source in images and other in images:
                    neighbours.setdefault(images[source], []).append((images[other], count))
    photos = []
    for file, (index, name) in names.items():
        links = neighbours.get(file, [])
        connected = sum(other in registered for other, _ in links)
        ok = file in registered
        reason = '已注册到主稀疏模型' if ok else ('有效特征较少，检查模糊、反光或低纹理' if features.get(file, 0)<100 else '与主模型没有足够已验证连接，补拍连接两组视角的过渡照片' if connected<2 else '有匹配但未进入主模型，可能有几何歧义、遮挡或独立子模型；先检查照片')
        photos.append({'index': index, 'name': name, 'registered': ok, 'features': features.get(file, 0),
                       'verified_neighbours': len(links), 'registered_neighbours': connected,
                       'reason': reason, 'thumbnail': f'/api/jobs/{job["id"]}/photos/{index}?revision={job.get("revision", 1)}'})
    samples, weak, count = [], 0, 0
    with (Path(text_model)/'points3D.txt').open() as stream:
        for line in stream:
            if line.startswith('#') or not line.strip():
                continue
            f = line.split()
            count += 1
            track = (len(f)-8)//2
            error = float(f[7])
            weak += track < 3 or error > 2
            if len(samples)<8000 and count % 10 == 1:
                samples.append([*[float(v) for v in f[1:4]], *[int(v) for v in f[4:7]]])
    report = {'version': VERSION, 'status': 'ready', 'input': len(names), 'registered': len(poses),
              'unregistered': [p for p in photos if not p['registered']], 'photos': photos, 'cameras': poses,
              'points': samples, 'point_count': count, 'weak_point_count': int(weak),
              'weak_point_rule': '轨迹少于3张照片或重投影误差大于2像素；只是弱证据，不等同于真实破洞。',
              'capture_mode': job['settings'].get('capture_mode', 'unknown'),
              'coverage': orbit_guidance(poses, job['settings'].get('scan_type', 'object') == 'object' and job['settings'].get('capture_mode') == 'static_orbit'),
              'limitations': ['仅适用于静止物体绕拍，转盘、反光、背景和低纹理可能误导诊断。', '坐标未标定，箭头是相对建议，不能推断真实距离或上下方向。', '未注册仅指未进入选定主模型，不代表照片一定无用；照片不会自动删除。']}
    publish(root/'diagnostics.json', report)
    return report

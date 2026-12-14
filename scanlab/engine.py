import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import cv2
import numpy as np
import psutil
from PIL import Image, ImageOps, ExifTags

from . import store, diagnostics

TOOLS = Path(os.environ.get('SCANLAB_TOOLS', '/opt/3d-scan-lab/tools'))
BLENDER = os.environ.get('SCANLAB_BLENDER', '/opt/3d-scan-lab/blender/blender')
cv2.setNumThreads(1)

class Cancelled(Exception):
    pass

def check_cancel(job, stop):
    if stop.is_set():
        raise InterruptedError('Worker 正在停止，任务可重试')
    if store.cancel_path(job['id']).exists():
        raise Cancelled('用户取消任务')
    if shutil.disk_usage(store.DATA).free < 10 * 1024**3:
        raise RuntimeError('磁盘剩余不足 10GiB，已停止计算')

def log(root, text):
    with (root / 'job.log').open('ab') as f:
        if f.tell() < 20 * 1024**2:
            f.write((text + '\n').encode(errors='replace'))

def preprocess(job, root, stop, write_images=True):
    images = root / 'images'
    images.mkdir(exist_ok=True)
    (root / 'thumbnails').mkdir(exist_ok=True)
    items, warnings, sizes = [], [], set()
    for index, item in enumerate(job['manifest']):
        check_cancel(job, stop)
        with Image.open(root / 'originals' / item['file']) as original:
            metadata = {ExifTags.TAGS.get(k, str(k)): str(v).strip('\0')[:200] for k, v in original.getexif().items() if ExifTags.TAGS.get(k) in {'Make', 'Model', 'FocalLength', 'ExposureTime', 'FNumber', 'Orientation'}}
            image = ImageOps.exif_transpose(original).convert('RGB')
            original_size = list(image.size)
            sizes.add(tuple(original_size))
            image.thumbnail((job['settings']['max_image_size'],) * 2, Image.Resampling.LANCZOS)
            small = image.copy()
            small.thumbnail((800, 800))
            grey = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2GRAY)
            metrics = diagnostics.photo_metrics(grey)
            blur = metrics['blur_score']
            dark = metrics['dark_fraction']
            bright = metrics['bright_fraction']
            issues = []
            if blur < 35:
                issues.append('可能模糊')
            if dark > .6:
                issues.append('可能欠曝')
            if bright > .6:
                issues.append('可能过曝 / 大面积浅色背景')
            if write_images:
                image.save(images / f'{index + 1:04d}.jpg', quality=95)
            thumb = image.copy()
            thumb.thumbnail((320, 320))
            thumb.save(root / 'thumbnails' / f'{index + 1:04d}.jpg', quality=80)
            items.append({'name': item['original_name'], 'resolution': original_size, 'processed_size': list(image.size), 'blur_score': round(blur, 2), 'dark_fraction': round(dark, 3), 'bright_fraction': round(bright, 3), 'issues': issues, 'exif': metadata})
        items[-1].update(metrics, index=index+1, thumbnail=f'/api/jobs/{job["id"]}/photos/{index+1}?revision={job.get("revision", 1)}')
        log(root, f'照片 {index + 1}/{len(job["manifest"])} 检查完成：{item["original_name"]}')
    if len(items) < 20:
        warnings.append('少于 20 张照片，覆盖或重建稳定性可能不足')
    if len(sizes) > 1:
        warnings.append('包含多种尺寸，已使用独立相机读取模式')
    if any(x['issues'] for x in items):
        warnings.append('部分照片存在质量提示；评分仅为启发式，不能保证可重建')
    method = diagnostics.finish_quality(items)
    if any(x['issues'] for x in items) and not any('质量提示' in w for w in warnings):
        warnings.append('部分照片存在质量提示，请检查主体对焦和光照；不自动剔除照片')
    report = {'count': len(items), 'warnings': warnings, 'items': items, 'originals_preserved': True, 'scale_calibrated': False, **method}
    diagnostics.publish(root / 'quality.json', report)

def terminate(process):
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
    except ProcessLookupError:
        pass

def command(job, stage, args, root, stop):
    check_cancel(job, stop)
    with (root / 'commands.jsonl').open('a') as f:
        f.write(json.dumps({'stage': stage['name'], 'argv': [str(a) for a in args], 'time': time.time()}) + '\n')
    env = dict(os.environ, OMP_NUM_THREADS=str(job['settings']['threads']), OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1', QT_QPA_PLATFORM='offscreen')
    process = subprocess.Popen([str(a) for a in args], cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)

    def drain():
        with (root / 'job.log').open('ab') as f:
            warned = False
            while block := process.stdout.read1(4096):
                if f.tell() < 20 * 1024**2:
                    f.write(block)
                    f.flush()
                elif not warned:
                    f.write(b'\n[Log size limit reached; remaining output discarded.]\n')
                    f.flush()
                    warned = True
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    previous_cpu, previous_time, last_save = None, time.monotonic(), 0
    try:
        while process.poll() is None:
            check_cancel(job, stop)
            try:
                procs = [psutil.Process(process.pid)]
            except psutil.NoSuchProcess:
                process.wait()
                break
            try:
                procs += procs[0].children(recursive=True)
            except psutil.Error:
                pass
            rss = cpu = 0
            for proc in procs:
                try:
                    rss += proc.memory_info().rss
                    times = proc.cpu_times()
                    cpu += times.user + times.system
                except psutil.Error:
                    pass
            now = time.monotonic()
            percent = 0 if previous_cpu is None else max(0, (cpu - previous_cpu) / max(.001, now - previous_time) * 100)
            previous_cpu, previous_time = cpu, now
            stage['peak_rss'] = max(stage.get('peak_rss', 0), rss)
            stage['peak_cpu'] = max(stage.get('peak_cpu', 0), percent)
            job['resources'] = {'rss': rss, 'cpu_percent': round(percent, 1), 'elapsed': time.time() - stage['started']}
            if now - last_save > 2:
                store.save(job)
                last_save = now
            time.sleep(.5)
        reader.join(timeout=3)
        if process.returncode:
            raise RuntimeError(f'{stage["name"]}执行失败（退出码 {process.returncode}），请查看日志')
    finally:
        terminate(process)
        reader.join(timeout=3)

def analyze_sparse(root, job):
    candidates = []
    for model in (root / 'sparse').iterdir():
        if not model.is_dir():
            continue
        result = subprocess.run(['/usr/bin/colmap', 'model_analyzer', '--path', str(model)], capture_output=True, text=True, timeout=30)
        text = result.stdout + result.stderr
        (root / f'model-{model.name}.txt').write_text(text)
        registered = re.search(r'Registered images:\s*(\d+)', text)
        points = re.search(r'Points:\s*(\d+)', text)
        if result.returncode == 0 and registered and points:
            candidates.append((int(registered[1]), int(points[1]), model))
    if not candidates:
        raise RuntimeError('没有生成有效稀疏模型。请增加重叠、纹理和拍摄角度')
    registered, points, model = max(candidates, key=lambda x: (x[0], x[1]))
    if registered < 3 or points < 20:
        raise RuntimeError('有效位姿或稀疏点过少，无法继续稠密重建')
    info = {'registered': registered, 'input': job['photo_count'], 'points': points, 'model': model.name, 'warnings': []}
    if registered < job['photo_count']:
        info['warnings'].append(f'仅注册 {registered}/{job["photo_count"]} 张照片，覆盖可能不完整')
    (root / 'sfm.json').write_text(json.dumps(info, ensure_ascii=False, indent=2))
    return model

class ReconstructionEngine:
    def __init__(self, job, stop):
        self.job, self.stop = job, stop
        self.root = store.directory(job['id'], job.get('revision', 1))
        for folder in ['sparse', 'dense', 'mvs', 'exports']:
            (self.root / folder).mkdir(exist_ok=True)

    def execute(self):
        job, root = self.job, self.root
        settings = job['settings']
        threads = str(settings['threads'])
        level = {'fast': '2', 'standard': '1', 'high': '0'}[settings['quality']]
        minimum = '320' if settings['quality'] == 'fast' else '640'
        mvs = root / 'mvs'
        best = None
        for index, stage in enumerate(job['stages']):
            check_cancel(job, self.stop)
            if stage['status'] == 'done':
                if index == 3:
                    best = analyze_sparse(root, job)
                continue
            stage.update(status='running', started=time.time())
            job['stage_index'] = index
            store.save(job)
            log(root, '\n=== ' + stage['name'] + ' ===')
            run = lambda args: command(job, stage, args, root, self.stop)
            if index == 0:
                preprocess(job, root, self.stop)
            elif index == 1:
                run(['/usr/bin/colmap', 'feature_extractor', '--database_path', root / 'database.db', '--image_path', root / 'images', '--ImageReader.single_camera', '0', '--SiftExtraction.use_gpu', '0', '--SiftExtraction.num_threads', threads, '--SiftExtraction.max_image_size', str(settings['max_image_size'])])
                with sqlite3.connect(root / 'database.db') as con:
                    actual = con.execute('SELECT count(*) FROM images').fetchone()[0]
                if actual != job['photo_count']:
                    raise RuntimeError(f'照片入库不完整：{actual}/{job["photo_count"]}')
            elif index == 2:
                run(['/usr/bin/colmap', 'exhaustive_matcher', '--database_path', root / 'database.db', '--SiftMatching.use_gpu', '0', '--SiftMatching.num_threads', threads])
            elif index == 3:
                run(['/usr/bin/colmap', 'mapper', '--database_path', root / 'database.db', '--image_path', root / 'images', '--output_path', root / 'sparse', '--Mapper.num_threads', threads])
                best = analyze_sparse(root, job)
                run(['/usr/bin/colmap', 'model_converter', '--input_path', best, '--output_path', root / 'sparse.ply', '--output_type', 'PLY'])
                text_model = root / 'sparse-text'
                text_model.mkdir(exist_ok=True)
                run(['/usr/bin/colmap', 'model_converter', '--input_path', best, '--output_path', text_model, '--output_type', 'TXT'])
                diagnostics.build_report(root, job, text_model)
            elif index == 4:
                run(['/usr/bin/colmap', 'image_undistorter', '--image_path', root / 'images', '--input_path', best, '--output_path', root / 'dense', '--output_type', 'COLMAP', '--max_image_size', str(settings['max_image_size'])])
            elif index == 5:
                run([TOOLS / 'InterfaceCOLMAP', '-i', root / 'dense', '-o', mvs / 'scene.mvs', '--max-threads', threads])
            elif index == 6:
                run([TOOLS / 'DensifyPointCloud', '-i', mvs / 'scene.mvs', '-o', mvs / 'dense.mvs', '-w', mvs, '--resolution-level', level, '--max-resolution', str(settings['max_image_size']), '--min-resolution', minimum, '--number-views', '5', '--max-threads', threads])
            elif index == 7:
                run([TOOLS / 'ReconstructMesh', '-i', mvs / 'dense.mvs', '-o', mvs / 'mesh.mvs', '-w', mvs, '--archive-type', '1', '--max-threads', threads])
            elif index == 8:
                run([TOOLS / 'RefineMesh', '-i', mvs / 'mesh.mvs', '-o', mvs / 'refined.mvs', '-w', mvs, '--archive-type', '1', '--resolution-level', level, '--min-resolution', minimum, '--scales', '1' if settings['quality'] == 'fast' else '2', '--reduce-memory', '1', '--max-threads', threads])
            elif index == 9:
                run([TOOLS / 'TextureMesh', '-i', mvs / 'refined.mvs', '-o', mvs / 'textured.mvs', '-w', mvs, '--archive-type', '1', '--export-type', 'obj', '--max-texture-size', '2048' if settings['quality'] == 'fast' else '4096', '--global-seam-leveling', '0', '--local-seam-leveling', '0', '--max-threads', threads])
            elif index == 10:
                run([BLENDER, '--background', '--factory-startup', '--threads', threads, '--python', str(Path(__file__).parent / 'export_model.py'), '--', str(mvs / 'textured.obj'), str(root / 'exports')])
                report = json.loads((root / 'exports/report.json').read_text())
                if not report.get('glb_reimport', {}).get('matches_source_triangle_count'):
                    raise RuntimeError('GLB 重导入验证未通过')
                report['sfm'] = json.loads((root / 'sfm.json').read_text())
                (root / 'exports/report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
                (root / 'exports/README.txt').write_text('用户上传照片的原始重建成果。尺度未校准，不保证封闭或几何完整；请参阅report.json中的边界与连通分量检查。\n', encoding='utf-8')
                with zipfile.ZipFile(root / 'exports/model.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
                    for path in (root / 'exports').rglob('*'):
                        if path.is_file() and path.name != 'model.zip':
                            archive.write(path, str(path.relative_to(root / 'exports')))
            required = {0: ['quality.json'], 1: ['database.db'], 2: ['database.db'], 3: ['sparse.ply', 'sfm.json'], 4: ['dense/sparse/cameras.bin', 'dense/sparse/images.bin'], 5: ['mvs/scene.mvs'], 6: ['mvs/dense.mvs', 'mvs/dense.ply'], 7: ['mvs/mesh.mvs', 'mvs/mesh.ply'], 8: ['mvs/refined.mvs', 'mvs/refined.ply'], 9: ['mvs/textured.obj', 'mvs/textured.mtl'], 10: ['exports/model.glb', 'exports/model.zip', 'exports/report.json']}
            for relative in required[index]:
                if not (root / relative).is_file() or (root / relative).stat().st_size == 0:
                    raise RuntimeError('阶段输出缺失：' + relative)
            if index in {6, 7, 8}:
                ply = root / {6: 'mvs/dense.ply', 7: 'mvs/mesh.ply', 8: 'mvs/refined.ply'}[index]
                with ply.open('rb') as f:
                    header = []
                    for _ in range(100):
                        line = f.readline().decode(errors='replace').strip()
                        header.append(line)
                        if line == 'end_header':
                            break
                if not any(re.fullmatch(r'element vertex [1-9]\d*', line) for line in header):
                    raise RuntimeError('点云或网格没有有效顶点')
                if index in {7, 8} and not any(re.fullmatch(r'element face [1-9]\d*', line) for line in header):
                    raise RuntimeError('网格没有有效面')
            check_cancel(job, self.stop)
            stage.update(status='done', finished=time.time())
            store.save(job)
        job.update(status='completed', finished=time.time(), resources={})
        store.save(job)

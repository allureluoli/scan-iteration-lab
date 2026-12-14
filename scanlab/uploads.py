import hashlib
import io
import shutil
import stat
import warnings
import zipfile
from pathlib import Path, PurePosixPath

from PIL import Image

Image.MAX_IMAGE_PIXELS = 40_000_000
MAX_PHOTOS = 200
MAX_FILE = 30 * 1024**2
MAX_UPLOAD = 1024**3
MAX_EXPANDED = 2 * 1024**3
EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff'}

def validate_image(path):
    with warnings.catch_warnings():
        warnings.simplefilter('error', Image.DecompressionBombWarning)
        with Image.open(path) as image:
            if image.format not in {'JPEG', 'PNG', 'WEBP', 'TIFF'}:
                raise ValueError('图片格式不支持')
            if image.width < 128 or image.height < 128:
                raise ValueError('图片至少需要 128×128 像素')
            if image.width * image.height > 40_000_000:
                raise ValueError('单张图片不能超过 4000 万像素')
            image.verify()
        with Image.open(path) as image:
            if getattr(image, 'n_frames', 1) != 1:
                raise ValueError('不接受多帧图片，请上传独立照片')
            image.load()

def ingest(files, root, existing=None, minimum=3):
    raw = root / 'originals'
    raw.mkdir(parents=True)
    existing = existing or []
    count, total, expanded = len(existing), 0, sum(x['bytes'] for x in existing)
    manifest = [dict(x) for x in existing]
    hashes = {x['sha256'] for x in existing}

    def add(source, name, size):
        nonlocal count, expanded
        if size > MAX_FILE:
            raise ValueError('单张图片不能超过 30MiB')
        count += 1
        expanded += size
        if count > MAX_PHOTOS or expanded > MAX_EXPANDED:
            raise ValueError('最多上传 200 张照片，解压后总量不得超过 2GiB')
        suffix = Path(name).suffix.lower()
        if suffix not in EXTENSIONS:
            raise ValueError('只接受 JPEG、PNG、WebP、TIFF 图片')
        target = raw / f'{count:04d}{suffix}'
        digest = hashlib.sha256()
        written = 0
        with target.open('wb') as out:
            while block := source.read(1024 * 1024):
                written += len(block)
                if written > MAX_FILE:
                    raise ValueError('单张图片过大')
                digest.update(block)
                out.write(block)
        validate_image(target)
        checksum = digest.hexdigest()
        if checksum in hashes:
            raise ValueError('发现与已有照片或本批照片内容完全相同的重复文件，请仅上传新增照片')
        hashes.add(checksum)
        manifest.append({'file': target.name, 'original_name': Path(name.replace('\\', '/')).name[:180], 'sha256': checksum, 'bytes': written})

    for upload in files:
        upload.file.seek(0, 2)
        size = upload.file.tell()
        upload.file.seek(0)
        total += size
        if total > MAX_UPLOAD:
            raise ValueError('单次上传总量不能超过 1GiB')
        if Path(upload.filename or '').suffix.lower() == '.zip':
            with zipfile.ZipFile(upload.file) as archive:
                if len(archive.infolist()) > 500:
                    raise ValueError('ZIP 文件条目过多')
                for entry in archive.infolist():
                    name = entry.filename
                    path = PurePosixPath(name)
                    if '\\' in name or path.is_absolute() or '..' in path.parts or ':' in name or stat.S_ISLNK(entry.external_attr >> 16):
                        raise ValueError('ZIP 包含不安全路径或符号链接')
                    if entry.flag_bits & 1:
                        raise ValueError('不接受加密 ZIP')
                    if entry.is_dir() or '__MACOSX' in path.parts or path.name.startswith('.'):
                        continue
                    if entry.file_size > MAX_FILE or entry.file_size / max(1, entry.compress_size) > 200:
                        raise ValueError('ZIP 解压比例或图片大小异常')
                    with archive.open(entry) as source:
                        add(source, name, entry.file_size)
        else:
            add(upload.file, upload.filename or 'image.jpg', size)
    if count - len(existing) < minimum:
        raise ValueError(f'至少上传 {minimum} 张新增照片')
    return manifest

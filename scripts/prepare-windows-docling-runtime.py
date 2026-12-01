#!/usr/bin/env python3
"""Revise a verified Windows document component to use the compatible NumPy wheel."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import runpy
import shutil
import tempfile
from zipfile import ZipFile

BGE = runpy.run_path(str(Path(__file__).with_name("prepare-windows-bge-runtime.py")))


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def revise(source, wheel, output):
    source = source.resolve(strict=True)
    wheel = wheel.resolve(strict=True)
    manifest = json.loads((source / 'manifest.json').read_text())
    if (manifest.get('schema'), manifest.get('platform'), manifest.get('component_version')) != (
            1, 'windows-x86_64', '2.140.0-documents.1'):
        raise ValueError('Expected the original Windows document component')
    if wheel.name != BGE['NUMPY_WHEEL'] or digest(wheel) != BGE['NUMPY_SHA256']:
        raise ValueError('Expected the verified compatible NumPy wheel')
    if output.exists():
        raise ValueError('Refusing to replace an existing document component')
    expected = set()
    for file in manifest['files']:
        path = PurePosixPath(file['path'])
        if path.is_absolute() or '..' in path.parts or '\\' in file['path'] or ':' in file['path']:
            raise ValueError('Unsafe source component path')
        target = source / file['path']
        if target.is_symlink() or not target.is_file() or target.stat().st_size != file['size'] or digest(target) != file['sha256']:
            raise ValueError(f'Source component checksum mismatch: {file["path"]}')
        expected.add(file['path'])
    for entry in source.rglob('*'):
        if entry.is_symlink() or (entry.is_file() and entry.relative_to(source).as_posix() not in expected | {'manifest.json'}):
            raise ValueError('Source component contains unlisted or linked files')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='docling-revision-', dir=output.parent) as temporary:
        root = Path(temporary) / 'component'
        shutil.copytree(source, root)
        packages = root / manifest['site_packages']
        for old in [packages / 'numpy', packages / 'numpy.libs', *packages.glob('numpy-*.dist-info')]:
            if old.exists():
                shutil.rmtree(old)
        with ZipFile(wheel) as archive:
            for name in archive.namelist():
                path = PurePosixPath(name)
                if path.is_absolute() or '..' in path.parts or '\\' in name or ':' in name:
                    raise ValueError('Unsafe wheel path')
            archive.extractall(packages)
        requirements = root / 'requirements.txt'
        text, count = re.subn(r'^numpy==[^\n]*(?:\n[ \t]+--hash=[^\n]*)*',
            'numpy==2.3.5 --hash=sha256:' + BGE['NUMPY_SHA256'], requirements.read_text(), flags=re.MULTILINE)
        if count != 1:
            raise ValueError('Expected exactly one NumPy requirement')
        requirements.write_text(text, encoding='utf-8')
        manifest['component_version'] = '2.140.0-documents.2'
        manifest['requirements_sha256'] = digest(requirements)
        manifest['files'] = [dict(path=p.relative_to(root).as_posix(), size=p.stat().st_size, sha256=digest(p))
            for p in sorted(root.rglob('*')) if p.is_file() and p != root / 'manifest.json']
        (root / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        root.rename(output)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--numpy-wheel', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(revise(args.source, args.numpy_wheel, args.output).resolve())

#!/usr/bin/env python3
"""Finalize an already compiled UOS DEB without rebuilding unchanged native code."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PREFIX = Path('usr/lib/sag-wiki')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def finalize(source, output):
    checksum = source.with_name(source.name + '.sha256').read_text().split()[0]
    if digest(source) != checksum:
        raise ValueError('Input DEB checksum mismatch')
    stage = output / 'native-root'
    if stage.exists():
        raise ValueError('Finalization requires a fresh staging directory')
    output.mkdir(parents=True, exist_ok=True)
    subprocess.run(['dpkg-deb', '--raw-extract', str(source), str(stage)], check=True)
    app = stage / PREFIX
    metadata_path = app / 'build.json'
    metadata = json.loads(metadata_path.read_text())
    if metadata['format'] != 'deb-private-runtime' or metadata['version'] != '0.3.11':
        raise ValueError('Unexpected compatibility payload identity')
    native = [app / 'usr/bin/sag-desktop', app / 'usr/lib/SAG Wiki/bin/sag',
              app / 'usr/lib/SAG Wiki/bin/qpdf/bin/qpdf']
    hashes = {str(p.relative_to(stage)): digest(p) for p in native}
    launcher = stage / 'usr/bin/sag-desktop'
    content = launcher.read_text()
    if content.count('export WEBKIT_FORCE_SANDBOX=1\n') != 1:
        raise ValueError('Unexpected launcher; refusing an ambiguous transformation')
    launcher.write_text(content.replace('export WEBKIT_FORCE_SANDBOX=1\n', ''))
    for path in app.rglob('*'):
        if path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o6000:
            path.chmod(path.stat().st_mode & 0o777)
    commit = subprocess.check_output(['git', '-c', 'safe.directory=' + str(ROOT),
        '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    metadata.update({'native_source_commit': metadata['source_commit'],
                     'packaging_commit': commit, 'input_deb_sha256': checksum,
                     'native_binary_sha256': hashes, 'requires_user_namespaces': False,
                     'renderer_mode': 'upstream Tauri WebKitGTK 4.1 default; no namespace sandbox',
                     'privileged_helpers': False})
    metadata_path.write_text(json.dumps(metadata, indent=2) + '\n')
    if hashes != {str(p.relative_to(stage)): digest(p) for p in native}:
        raise ValueError('Native executable bytes changed during finalization')
    subprocess.run(['python3', str(ROOT / 'scripts/verify-uos20-private-runtime.py'), str(stage)], check=True)
    artifact = output / source.name
    subprocess.run(['dpkg-deb', '--root-owner-group', '-Zxz', '-z6', '--uniform-compression', '--build', str(stage), str(artifact)],
                   check=True, env={**os.environ, 'DPKG_DEB_THREADS_MAX': '2'})
    members = subprocess.check_output(['ar', 't', str(artifact)], text=True).splitlines()
    if members != ['debian-binary', 'control.tar.xz', 'data.tar.xz']:
        raise ValueError(f'Unexpected DEB compression: {members}')
    artifact.with_name(artifact.name + '.sha256').write_text(digest(artifact) + '  ' + artifact.name + '\n')
    print(artifact)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    finalize(args.source.resolve(), args.output.resolve())

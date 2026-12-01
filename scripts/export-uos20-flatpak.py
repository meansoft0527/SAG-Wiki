#!/usr/bin/env python3
"""Export an app plus installed runtime/GL bundles for offline use."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
APP = 'com.sag.desktop'


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def runtime_refs(value):
    refs = sorted(set(line.strip() for line in value.splitlines() if line.strip()))
    selected = []
    for ref in refs:
        if '\t' in ref:
            ref = 'runtime/' + '/'.join(ref.split())
        elif len(ref.split('/')) == 3:
            ref = 'runtime/' + ref
        parts = ref.split('/')
        if len(parts) != 4 or parts[0] != 'runtime' or parts[2] != 'x86_64':
            raise ValueError(f'Invalid runtime ref: {ref}')
        if any(not re.fullmatch(r'[A-Za-z0-9_.-]+', part) or part in ('.', '..') for part in parts):
            raise ValueError(f'Invalid runtime ref: {ref}')
        name = parts[1]
        # Locale extensions are optional and often only partially installed.
        # Exporting their complete upstream commit would reference absent data.
        # The app supplies its own UI translations; host portals retain theirs.
        if name.endswith('.Locale'):
            continue
        if (name == 'org.gnome.Platform'
                or name.startswith('org.freedesktop.Platform.')):
            selected.append(ref)
    if 'runtime/org.gnome.Platform/x86_64/51' not in selected:
        raise ValueError('Required GNOME runtime is not installed')
    return selected


def export(output, repository, metadata_file):
    if output.exists():
        raise ValueError('Release output directory must be fresh')
    metadata = json.loads(metadata_file.read_text())
    if metadata['source_dirty']:
        raise ValueError('Publishing requires a clean committed product source')
    version = metadata['version']
    kit = output / f'SAG-Wiki-{version}-UOS20-x64-Offline'
    kit.mkdir(parents=True)
    subprocess.run(['flatpak', 'build-bundle', '--arch=x86_64', str(repository),
                    str(kit / f'app-{APP}.flatpak'), APP, 'uos20-x64'], check=True)
    installed = command('flatpak', 'list', '--user', '--runtime', '--columns=application,arch,branch')
    deployment = Path(command('flatpak', 'info', '--user', '--show-location',
                              'org.gnome.Platform//51'))
    # --show-location is .../runtime/ID/ARCH/BRANCH/COMMIT/files; its parent
    # installation contains the OSTree repository used by build-bundle.
    candidates = [parent / 'repo' for parent in deployment.parents]
    runtime_repo = next((path for path in candidates if (path / 'config').is_file()), None)
    if runtime_repo is None:
        raise ValueError('Unable to locate the installed Flatpak runtime repository')
    exported = []
    for ref in runtime_refs(installed):
        _, name, arch, branch = ref.split('/')
        filename = f'runtime-{name}-{arch}-{branch}.flatpak'
        subprocess.run(['flatpak', 'build-bundle', '--runtime', f'--arch={arch}',
                        str(runtime_repo), str(kit / filename), name, branch], check=True)
        exported.append({'ref': ref, 'commit': command('flatpak', 'info', '--user', '--show-commit', ref),
                         'file': filename})
    metadata['runtime_bundles'] = exported
    metadata['app_commit'] = command('flatpak', 'info', '--user', '--show-commit', APP + '/x86_64/uos20-x64')
    for source in (ROOT / 'scripts/check-uos20-x64.sh', ROOT / 'packaging/flatpak/install-uos20-x64.sh'):
        shutil.copy2(source, kit)
    (kit / 'metadata-uos20-x64.json').write_text(json.dumps(metadata, indent=2) + '\n')
    (kit / 'README.txt').write_text(
        'SAG Wiki UOS 20 x64 compatibility candidate / 兼容性候选版\n\n'
        'Use the complete extracted folder. Requires Flatpak >= 1.14 from the official UOS repositories.\n'
        '请保留解压后的完整目录，并由管理员通过统信官方源安装 Flatpak >= 1.14。\n'
        'Run without sudo / 普通用户运行：sh install-uos20-x64.sh\n'
        'Launch / 启动：flatpak run --user --branch=uos20-x64 com.sag.desktop\n'
        'Includes application and runtime bundles; the installer does not download dependencies.\n'
        '包含应用和运行库，安装脚本不会联网下载依赖。尚未通过目标 UOS 电脑实机验收。\n')
    files = sorted(path for path in kit.iterdir() if path.is_file())
    checksums = []
    for path in files:
        with path.open('rb') as stream:
            checksums.append(f'{hashlib.file_digest(stream, "sha256").hexdigest()}  {path.name}\n')
    (kit / 'SHA256SUMS.txt').write_text(''.join(checksums))
    archive = output / (kit.name + '.tar.gz')
    with tarfile.open(archive, 'w:gz') as tar:
        tar.add(kit, arcname=kit.name)
    with archive.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    (output / (archive.name + '.sha256')).write_text(f'{digest}  {archive.name}\n')
    print(archive)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'release-artifacts/uos20-x64')
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--metadata', type=Path, required=True)
    args = parser.parse_args()
    export(args.output.resolve(), args.repository.resolve(), args.metadata.resolve())

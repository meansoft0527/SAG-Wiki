#!/usr/bin/env python3
"""Stage the x64 desktop and every Tauri resource for an isolated Flatpak."""
import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, env={**os.environ, 'LC_ALL': 'C'}, text=True).strip()


def copy_resources(source, destination, resources):
    for name in resources:
        relative = Path(name)
        if relative.is_absolute() or '..' in relative.parts or '*' in name:
            raise ValueError(f'Unsupported resource path: {name}')
        origin = source / relative
        target = destination / relative
        if origin.is_dir():
            shutil.copytree(origin, target)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, target)


def verify_elf_tree(directory):
    requirements = []
    count = 0
    for path in directory.rglob('*'):
        if not path.is_file():
            continue
        with path.open('rb') as stream:
            if stream.read(4) != b'\x7fELF':
                continue
        count += 1
        header = command('readelf', '-h', str(path))
        if not re.search(r'Machine:\s+Advanced Micro Devices X86-64\b', header):
            raise ValueError(f'Non-x64 ELF: {path}')
        symbols = command('readelf', '--version-info', str(path))
        requirements.extend(tuple(map(int, value.split('.'))) for value in
                            re.findall(r'\bGLIBC_(\d+\.\d+(?:\.\d+)?)\b', symbols))
    if count < 3:
        raise ValueError('Desktop, CLI and QPDF native binaries must all be present')
    return '.'.join(map(str, max(requirements, default=(0, 0))))


def stage(output, target_directory):
    if output.exists():
        raise ValueError('Flatpak staging directory must be fresh')
    config = json.loads((ROOT / 'src-tauri/tauri.conf.json').read_text())
    version = json.loads((ROOT / 'package.json').read_text())['version']
    if config['productName'] != 'SAG Wiki' or config['identifier'] != 'com.sag.desktop' or config['version'] != version:
        raise ValueError('Flatpak product identity or version mismatch')
    desktop = target_directory / 'x86_64-unknown-linux-gnu/release/sag-desktop'
    cli = ROOT / 'src-tauri/bin/sag'
    identity = json.loads(command(str(cli), '--build-info'))
    if identity['version'] != version or identity['channel'] != 'release':
        raise ValueError('Bundled CLI must be the matching release build')
    payload = output / 'payload'
    (payload / 'bin').mkdir(parents=True)
    shutil.copy2(desktop, payload / 'bin/sag-desktop')
    copy_resources(ROOT / 'src-tauri', payload / 'lib/SAG Wiki', config['bundle']['resources'])
    packaging = ROOT / 'packaging/flatpak'
    for name in ('sag-cli', 'xdg-open'):
        shutil.copy2(packaging / name, payload / 'bin' / name)
        (payload / 'bin' / name).chmod(0o755)
    (payload / 'libexec/sag-wiki').mkdir(parents=True)
    shutil.copy2(packaging / 'verify-runtime.sh', payload / 'libexec/sag-wiki/verify-runtime.sh')
    (payload / 'libexec/sag-wiki/verify-runtime.sh').chmod(0o755)
    for path in (payload / 'bin/sag-desktop', payload / 'lib/SAG Wiki/bin/sag',
                 payload / 'lib/SAG Wiki/bin/qpdf/bin/qpdf'):
        if not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError(f'Missing executable permission: {path}')
    for size in ('32x32', '128x128'):
        icons = payload / f'share/icons/hicolor/{size}/apps'
        icons.mkdir(parents=True)
        shutil.copy2(ROOT / f'src-tauri/icons/{size}.png', icons / 'com.sag.desktop.png')
    applications = payload / 'share/applications'
    applications.mkdir(parents=True)
    shutil.copy2(packaging / 'com.sag.desktop.desktop', applications)
    metainfo = payload / 'share/metainfo'
    metainfo.mkdir(parents=True)
    (metainfo / 'com.sag.desktop.metainfo.xml').write_text(f'''<?xml version="1.0" encoding="UTF-8"?>
<component type="desktop-application">
  <id>com.sag.desktop</id>
  <name>SAG Wiki</name>
  <summary>Local knowledge base and document search</summary>
  <metadata_license>CC0-1.0</metadata_license>
  <project_license>MIT</project_license>
  <description><p>Search and manage local knowledge with the SAG Wiki desktop application.</p></description>
  <launchable type="desktop-id">com.sag.desktop.desktop</launchable>
  <url type="homepage">https://github.com/Zleap-AI/SAG-Wiki</url>
  <releases><release version="{version}" date="{date.today().isoformat()}"/></releases>
</component>
''')
    metadata = {
        'schema': 1, 'version': version, 'source_commit': command('git', 'rev-parse', 'HEAD'),
        'source_dirty': bool(command('git', 'status', '--porcelain')),
        'target': 'x86_64-unknown-linux-gnu', 'format': 'flatpak',
        'runtime': 'org.gnome.Platform/x86_64/51', 'build_identity': identity,
        'binary_glibc_requirement': verify_elf_tree(payload),
        'host_target': 'UOS Desktop 20 x64; host glibc 2.28; Flatpak >= 1.14',
        'uos_acceptance': 'Pending physical device validation',
    }
    (payload / 'share/sag-wiki').mkdir(parents=True)
    (payload / 'share/sag-wiki/build.json').write_text(json.dumps(metadata, indent=2) + '\n')
    shutil.copy2(packaging / 'com.sag.desktop.json', output)
    print(json.dumps(metadata, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / '.cache/uos20-flatpak/context')
    parser.add_argument('--target-directory', type=Path,
                        default=Path(os.environ.get('CARGO_TARGET_DIR', ROOT / 'src-tauri/target')))
    args = parser.parse_args()
    stage(args.output.resolve(), args.target_directory.resolve())

#!/usr/bin/env python3
"""Build a DEB with a private Debian runtime; never modifies host libc."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PREFIX = '/usr/lib/sag-wiki'


def run(*args):
    if args[0] == 'git':
        args = ('git', '-c', 'safe.directory=' + str(ROOT), *args[1:])
    return subprocess.check_output(args, text=True).strip()


def elf(path):
    if not path.is_file() or path.is_symlink():
        return False
    with path.open('rb') as stream:
        return stream.read(4) == b'\x7fELF'


def file_digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def stage_runtime(runtime, app, stage):
    private = app / 'runtime'
    # Keep all runtime modules (including dlopen inputs), assets and copyright notices.
    for name in ('usr/lib', 'usr/share', 'etc/fonts', 'etc/ssl/certs'):
        source = runtime / name
        if source.exists():
            shutil.copytree(source, private / name, symlinks=True, dirs_exist_ok=True)
    (app / 'wk').symlink_to('runtime/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1')
    (private / 'usr/bin').mkdir(parents=True)
    for name, short in [('bwrap', 'sagbw'), ('xdg-dbus-proxy', 'sag-dbus')]:
        shutil.copy2(runtime / 'usr/bin' / name, private / 'usr/bin' / name)
        (stage / 'usr/lib' / short).symlink_to('sag-wiki/runtime/usr/bin/' + name)
    webkit = private / 'usr/lib/x86_64-linux-gnu/libwebkit2gtk-4.1.so.0'
    webkit = webkit.resolve()
    data = webkit.read_bytes()
    # Release WebKit ignores WEBKIT_EXEC_PATH. Relocate its compiled paths,
    # retaining offsets and its existing sandbox (which exposes /usr/lib read-only).
    old = b'/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1'
    def relocate(match):
        original = match[0]
        new = original.replace(old, (PREFIX + '/wk').encode(), 1)
        return new + b'\0' * (len(original) - len(new))
    data, count = re.subn(re.escape(old) + rb'[^\0]*\0', relocate, data)
    if not count:
        raise ValueError('WebKit compiled process paths not found')
    for old_path, new_path in [(b'/usr/bin/bwrap', b'/usr/lib/sagbw'),
                               (b'/usr/bin/xdg-dbus-proxy', b'/usr/lib/sag-dbus')]:
        if old_path + b'\0' not in data:
            raise ValueError(f'WebKit sandbox helper path not found: {old_path}')
        data = data.replace(old_path + b'\0', new_path + b'\0' * (len(old_path) - len(new_path) + 1))
    webkit.write_bytes(data)
    # Resolve absolute runtime links against the staged root, never the host.
    for link in list(private.rglob('*')):
        if link.is_symlink() and os.readlink(link).startswith('/'):
            target = runtime / os.readlink(link).lstrip('/')
            if target.is_file():
                link.unlink()
                shutil.copy2(target, link)
    loader = private / 'usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'
    assert loader.is_file()
    return relocate_elfs(app, stage)


def relocate_elfs(app, stage):
    """Relocate new ELF inputs without rewriting an existing WebKit payload."""
    loader_path = PREFIX + '/runtime/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'
    library_path = ':'.join(PREFIX + '/runtime/' + p for p in (
        'usr/lib/x86_64-linux-gnu', 'usr/lib/x86_64-linux-gnu/pulseaudio',
        'usr/lib/x86_64-linux-gnu/blas', 'usr/lib/x86_64-linux-gnu/lapack'))
    manifest = []
    for path in app.rglob('*'):
        if path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o6000:
            path.chmod(path.stat().st_mode & 0o777)
        if not elf(path):
            continue
        header = run('readelf', '-h', str(path))
        if 'Advanced Micro Devices X86-64' not in header:
            raise ValueError(f'Non-amd64 runtime input: {path}')
        # Never patch the loader itself. Patch each dynamic executable and each
        # dlopen library so child processes also stay on the private runtime.
        if path != loader:
            dynamic = run('readelf', '-l', str(path))
            if 'INTERP' in dynamic:
                subprocess.run(['patchelf', '--set-interpreter', loader_path, str(path)], check=True)
            if 'DYNAMIC' in dynamic:
                original = run('patchelf', '--print-rpath', str(path))
                relative = ':'.join(p for p in original.split(':') if p.startswith('$ORIGIN'))
                subprocess.run(['patchelf', '--force-rpath', '--set-rpath',
                                ':'.join(filter(None, [relative, '$ORIGIN', library_path])), str(path)], check=True)
        manifest.append(str(path.relative_to(stage)))
    return manifest


def package(runtime, desktop, output, offline=None):
    sys.path.insert(0, str(ROOT / 'scripts'))
    from stage_uos20_resources import copy_resources
    version = json.loads((ROOT / 'package.json').read_text())['version']
    config = json.loads((ROOT / 'src-tauri/tauri.conf.json').read_text())
    if version != config['version'] or config['productName'] != 'SAG Wiki' or config['identifier'] != 'com.sag.desktop':
        raise ValueError('Desktop product identity/version mismatch')
    cli = ROOT / 'src-tauri/bin/sag'
    qpdf = ROOT / 'src-tauri/bin/qpdf/bin/qpdf'
    identity = json.loads(run(str(cli), '--build-info'))
    if identity['version'] != version or identity['channel'] != 'release':
        raise ValueError('Matching release CLI required')
    for executable in (desktop, cli, qpdf):
        if not elf(executable) or not os.access(executable, os.X_OK):
            raise ValueError(f'Missing native executable: {executable}')
    run(str(qpdf), '--version')
    output.mkdir(parents=True, exist_ok=True)
    stage = output / 'native-root'
    if stage.exists():
        raise ValueError(f'Remove stale staging directory first: {stage}')
    app = stage / PREFIX.lstrip('/')
    resources = app / 'usr/lib/SAG Wiki'
    resources.mkdir(parents=True)
    copy_resources(ROOT / 'src-tauri', resources, config['bundle']['resources'])
    offline_metadata = None
    if offline is not None:
        from stage_uos20_offline_resources import stage as stage_offline
        offline_metadata = stage_offline(offline, resources)
    (app / 'usr/bin').mkdir(parents=True)
    shutil.copy2(desktop, app / 'usr/bin/sag-desktop')
    private = app / 'runtime'
    manifest = stage_runtime(runtime, app, stage)
    if offline is not None:
        from stage_uos20_offline_resources import refresh_relocated_manifests
        refresh_relocated_manifests(resources)
    launcher = stage / 'usr/bin/sag-desktop'
    launcher.parent.mkdir(parents=True)
    (app / 'fonts.conf').write_text('<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd"><fontconfig><include ignore_missing="yes">/etc/fonts/fonts.conf</include><dir>' + PREFIX + '/runtime/usr/share/fonts</dir></fontconfig>\n')
    environment = ('GIO_MODULE_DIR', 'GSETTINGS_SCHEMA_DIR', 'GDK_PIXBUF_MODULE_FILE',
                   'XDG_DATA_DIRS', 'WEBKIT_EXEC_PATH', 'WEBKIT_INJECTED_BUNDLE_PATH',
                   'LIBGL_DRIVERS_PATH', 'FONTCONFIG_FILE', 'WEBKIT_DISABLE_DMABUF_RENDERER',
                   '__EGL_VENDOR_LIBRARY_FILENAMES', 'WEBKIT_FORCE_SANDBOX', 'PATH')
    save = '\n'.join('if [ "${' + name + '+x}" = x ]; then export SAG_UOS_HOST_' + name + '="${' + name + '}"; fi' for name in environment)
    host_tools = app / 'host-tools'
    host_tools.mkdir()
    restore = '\n'.join('if [ "${SAG_UOS_HOST_' + name + '+x}" = x ]; then export ' + name + '="$SAG_UOS_HOST_' + name + '"; else unset ' + name + '; fi\nunset SAG_UOS_HOST_' + name for name in environment)
    # Host browsers/file managers must not inherit modules compiled for private libc.
    opener = host_tools / 'xdg-open'
    opener.write_text('#!/bin/sh\nset -eu\n' + restore + '\nexec /usr/bin/xdg-open "$@"\n')
    opener.chmod(0o755)
    launcher.write_text('#!/bin/sh\nset -eu\n' + save + '''
base=/usr/lib/sag-wiki
export PATH="$base/host-tools:$PATH"
export LIBGL_DRIVERS_PATH="$base/runtime/usr/lib/x86_64-linux-gnu/dri"
export __EGL_VENDOR_LIBRARY_FILENAMES="$base/runtime/usr/share/glvnd/egl_vendor.d/50_mesa.json"
export WEBKIT_DISABLE_DMABUF_RENDERER=1
export FONTCONFIG_FILE="$base/fonts.conf"
export WEBKIT_EXEC_PATH="$base/runtime/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1"
export WEBKIT_INJECTED_BUNDLE_PATH="$WEBKIT_EXEC_PATH/injected-bundle"
export GIO_MODULE_DIR="$base/runtime/usr/lib/x86_64-linux-gnu/gio/modules"
export GSETTINGS_SCHEMA_DIR="$base/runtime/usr/share/glib-2.0/schemas"
export GDK_PIXBUF_MODULE_FILE="$base/runtime/usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders.cache"
export XDG_DATA_DIRS="$base/runtime/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
exec "$base/usr/bin/sag-desktop" "$@"
''')
    launcher.chmod(0o755)
    if offline is not None:
        launcher.write_text(launcher.read_text().replace('base=/usr/lib/sag-wiki',
            'export SAG_UOS_OFFLINE=1\nbase=/usr/lib/sag-wiki'))
    # gdk-pixbuf's generated cache contains absolute module paths.
    cache = private / 'usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/2.10.0/loaders.cache'
    if cache.exists():
        cache.write_text(cache.read_text().replace('"/usr/lib/', '"' + PREFIX + '/runtime/usr/lib/'))
    applications = stage / 'usr/share/applications'
    applications.mkdir(parents=True)
    (applications / 'com.sag.desktop.desktop').write_text('''[Desktop Entry]
Type=Application
Name=SAG Wiki
Exec=/usr/bin/sag-desktop %U
Icon=com.sag.desktop
Terminal=false
Categories=Office;Utility;
''')
    icons = stage / 'usr/share/icons/hicolor/128x128/apps'
    icons.mkdir(parents=True)
    shutil.copy2(ROOT / 'src-tauri/icons/128x128.png', icons / 'com.sag.desktop.png')
    source_hash = hashlib.sha256()
    names = subprocess.check_output(['git', '-c', 'safe.directory=' + str(ROOT), 'ls-files', '--cached', '--others', '--exclude-standard', '-z']).decode().split('\0')
    for name in sorted(set(filter(None, names))):
        source = ROOT / name
        if source.is_file():
            source_hash.update(name.encode() + b'\0' + hashlib.sha256(source.read_bytes()).digest())
    (app / 'runtime-packages.txt').write_text(run('dpkg-query', '--admindir=' + str(runtime / 'var/lib/dpkg'), '-W', '-f=${Package}\t${Version}\t${Architecture}\n') + '\n')
    metadata = {'version': version, 'source_tree_sha256': source_hash.hexdigest(), 'format': 'deb-private-runtime',
                'build_identity': identity, 'source_commit': run('git', 'rev-parse', 'HEAD'),
                'source_dirty': bool(run('git', 'status', '--porcelain')),
                'host_glibc': '2.28', 'private_glibc': '2.36',
                'elf_files': manifest, 'physical_uos_acceptance': 'not-performed', 'requires_user_namespaces': False,
                'renderer_mode': 'upstream Tauri WebKitGTK 4.1 default; no namespace sandbox'}
    if offline_metadata is not None:
        metadata['offline_delivery'] = offline_metadata
    (app / 'build.json').write_text(json.dumps(metadata, indent=2) + '\n')
    control = stage / 'DEBIAN'
    control.mkdir()
    package_version = version + ('+uos20offline.1' if offline is not None else '')
    (control / 'control').write_text(f'''Package: sag-wiki-uos20
Version: {package_version}
Architecture: amd64
Maintainer: meansoft0527 <meansoft0527@users.noreply.github.com>
Depends: libc6 (>= 2.28), xdg-utils
Conflicts: sag-desktop
Section: utils
Priority: optional
Description: SAG Wiki desktop with private compatibility runtime for UOS 20
 Bundles GTK, WebKitGTK and glibc under /usr/lib/sag-wiki.
 Does not replace host libraries. Physical UOS acceptance is pending.
''')
    suffix = '-Offline' if offline is not None else ''
    artifact = output / f'SAG-Wiki-{version}-UOS20-amd64{suffix}.deb'
    compression = '-z1' if offline is not None else '-z6'
    subprocess.run(['dpkg-deb', '--root-owner-group', '-Zxz', compression, '--uniform-compression', '--build', str(stage), str(artifact)], check=True)
    members = subprocess.check_output(['ar', 't', str(artifact)], text=True).splitlines()
    if members != ['debian-binary', 'control.tar.xz', 'data.tar.xz']:
        raise ValueError(f'Unexpected DEB compression: {members}')
    (output / (artifact.name + '.sha256')).write_text(file_digest(artifact) + '  ' + artifact.name + '\n')
    print(artifact)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--target', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=ROOT / 'release-artifacts/uos20-native')
    parser.add_argument('--offline-resources', type=Path, help='Verified complete Linux model/document/media resource tree')
    args = parser.parse_args()
    package(args.runtime, args.target, args.output, args.offline_resources)

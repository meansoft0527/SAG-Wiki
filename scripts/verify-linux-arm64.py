#!/usr/bin/env python3
"""Verify an ARM64 DEB, its embedded binaries and release provenance on Linux."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def verify(package, version):
    assert run('dpkg-deb', '-f', str(package), 'Architecture') == 'arm64', 'Wrong DEB architecture'
    assert run('dpkg-deb', '-f', str(package), 'Version') == version, 'Wrong DEB version'
    with tempfile.TemporaryDirectory(prefix='sag-arm64-package-') as temporary:
        root = Path(temporary)
        subprocess.run(['dpkg-deb', '-x', str(package), temporary], check=True)
        desktop = root / 'usr/bin/sag-desktop'
        clis = list(root.glob('usr/lib/*/bin/sag'))
        assert desktop.is_file() and len(clis) == 1, 'Desktop or bundled CLI missing'
        cli = clis[0]
        resources = cli.parent.parent
        qpdf = resources / 'bin/qpdf/bin/qpdf'
        assert qpdf.is_file(), 'Bundled QPDF missing'
        assert list(root.glob('usr/share/applications/*.desktop')), 'Desktop launcher missing'
        assert (resources / 'clipper').is_dir(), 'Clipper resources missing'
        assert (resources / 'licenses').is_dir(), 'License notices missing'
        # Check every bundled ELF, including QPDF shared libraries. A host-built
        # sidecar or a newer glibc requirement must never slip into the package.
        for path in root.rglob('*'):
            if not path.is_file():
                continue
            with path.open('rb') as stream:
                header = stream.read(4)
            if header != b'\x7fELF':
                continue
            header = run('readelf', '-h', str(path))
            assert re.search(r'Machine:\s+AArch64\b', header), f'Non-ARM64 ELF: {path}'
            symbols = run('readelf', '--version-info', str(path))
            versions = [tuple(map(int, value.split('.'))) for value in re.findall(r'\bGLIBC_(\d+\.\d+(?:\.\d+)?)\b', symbols)]
            assert all((value + (0,) * (3 - len(value))) <= (2, 36, 0) for value in versions), f'ELF requires glibc newer than 2.36: {path}'
            linked = subprocess.run(['ldd', str(path)], capture_output=True, text=True)
            assert 'not found' not in linked.stdout + linked.stderr, f'Unresolved libraries: {path}\n{linked.stdout}{linked.stderr}'
        for executable in (desktop, cli, qpdf):
            assert os.access(executable, os.X_OK), f'Executable permission missing: {executable}'
        identity = json.loads(run(str(cli), '--build-info'))
        assert identity['version'] == version and identity['channel'] == 'release', 'CLI identity mismatch'
        assert 'qpdf version' in run(str(qpdf), '--version').lower(), 'QPDF failed to start'
        return identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('--output', type=Path, default=Path('release-artifacts/linux-arm64'))
    args = parser.parse_args()
    version = json.loads(Path('package.json').read_text())['version']
    assert re.fullmatch(r'(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)', version), 'Expected stable source version'
    identity = verify(args.package, version)
    args.output.mkdir(parents=True, exist_ok=False)
    destination = args.output / f'SAG-Wiki-{version}-Linux-arm64.deb'
    shutil.copy2(args.package, destination)
    shutil.copy2('scripts/check-linux-arm64.sh', args.output)
    metadata = {
        'schema': 1, 'version': version, 'target': 'aarch64-unknown-linux-gnu',
        'source_commit': run('git', 'rev-parse', 'HEAD'),
        'packaging_commit': os.environ.get('SAG_PACKAGING_COMMIT', run('git', 'rev-parse', 'HEAD')),
        'baseline': 'Debian 12 ARM64; glibc >= 2.36; WebKitGTK 4.1',
        'uos_acceptance': 'Not verified on a UOS device', 'build_identity': identity,
        'files': {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in (destination, args.output / 'check-linux-arm64.sh')},
    }
    manifest = args.output / 'metadata-linux-arm64.json'
    manifest.write_text(json.dumps(metadata, indent=2) + '\n')
    checksums = {**metadata['files'], manifest.name: hashlib.sha256(manifest.read_bytes()).hexdigest()}
    (args.output / 'SHA256SUMS-linux-arm64.txt').write_text(''.join(f'{value}  {name}\n' for name, value in checksums.items()))
    print(f'Verified and staged {destination}')


if __name__ == '__main__':
    main()

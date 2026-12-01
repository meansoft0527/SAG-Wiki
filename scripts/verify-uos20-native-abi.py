#!/usr/bin/env python3
"""Static ABI gate for future native UOS 20 x64 packages, not an acceptance test."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

TARGET = Path(__file__).resolve().parents[1] / 'packaging/uos20-native/target.json'


def check_versions(output, maximum):
    # Check version *requirements*, not version definitions exported by a library.
    needs = re.search(r'Version needs section[^\n]*\n(.*?)(?=\nVersion .* section|\Z)', output, re.S)
    if not needs:
        if 'No version information found' in output or not output.strip():
            return
        if 'Version definition section' in output or 'Version symbols section' in output:
            return
        raise ValueError('Cannot identify ELF version requirements')
    limit = tuple(map(int, maximum.split('.')))
    for name in re.findall(r'\bName:\s+(GLIBC_[A-Za-z0-9_.]+)', needs[1]):
        numeric = re.fullmatch(r'GLIBC_(\d+(?:\.\d+)+)', name)
        if numeric is None:
            raise ValueError(f'Unrecognized glibc requirement: {name}')
        version = tuple(map(int, numeric[1].split('.')))
        width = max(len(version), len(limit))
        if version + (0,) * (width - len(version)) > limit + (0,) * (width - len(limit)):
            raise ValueError(f'{name} exceeds target glibc {maximum}')


def check_header(header, machine):
    if len(header) < 20 or header[:4] != b'\x7fELF':
        raise ValueError('Invalid ELF header')
    if header[4] != 2 or header[5] != 1 or int.from_bytes(header[18:20], 'little') != machine:
        raise ValueError('Expected a little-endian x86_64 ELF')


def verify(root, readelf='readelf'):
    target = json.loads(TARGET.read_text())
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Provide an extracted native package directory')
    count = 0
    for path in root.rglob('*'):
        if not path.is_file():
            continue
        if not path.resolve().is_relative_to(root):
            raise ValueError(f'Package symlink escapes its directory: {path}')
        with path.open('rb') as stream:
            header = stream.read(20)
        if header[:4] != b'\x7fELF':
            continue
        check_header(header, target['elf_machine'])
        symbols = subprocess.check_output([readelf, '--version-info', '--wide', str(path)],
            text=True, env={**os.environ, 'LC_ALL': 'C'}, stderr=subprocess.STDOUT)
        try:
            check_versions(symbols, target['glibc_maximum_required'])
        except ValueError as error:
            raise ValueError(f'{path.relative_to(root)}: {error}') from error
        count += 1
    if count == 0:
        raise ValueError('No native ELF files found; no package has been verified')
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--readelf', default='readelf')
    args = parser.parse_args()
    try:
        count = verify(args.directory, args.readelf)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'FAIL: {error}', file=sys.stderr)
        sys.exit(1)
    print(f'Static x64/glibc requirements passed for {count} ELF files. Dynamic and physical UOS acceptance remain unverified.')

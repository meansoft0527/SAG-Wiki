#!/usr/bin/env python3
"""Validate private-runtime ELF architecture, interpreter and direct dependency closure."""
import argparse
from pathlib import Path
import re
import subprocess

PREFIX = '/usr/lib/sag-wiki'
LOADER = PREFIX + '/runtime/usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2'


def verify(root):
    app = root / PREFIX.lstrip('/')
    root = root.resolve()
    libraries = set()
    for candidate in app.rglob('*'):
        if candidate.is_file() and candidate.resolve().is_relative_to(root):
            libraries.add(candidate.name)
        elif candidate.is_symlink() and '.so' in candidate.name:
            raise ValueError(f'Broken or escaping library symlink: {candidate}')
    count = 0
    errors = []
    for path in app.rglob('*'):
        if not path.is_file() or path.is_symlink():
            continue
        with path.open('rb') as stream:
            header = stream.read(20)
        if header[:4] != b'\x7fELF':
            continue
        if len(header) < 20 or header[4:6] != b'\x02\x01' or int.from_bytes(header[18:20], 'little') != 62:
            raise ValueError(f'Not x64 ELF: {path}')
        program = subprocess.check_output(['readelf', '-lW', str(path)], text=True)
        interpreter = re.search(r'Requesting program interpreter: (.*?)\]', program)
        if interpreter and interpreter[1] != LOADER:
            raise ValueError(f'Host interpreter in {path}: {interpreter[1]}')
        versions = subprocess.check_output(['readelf', '--version-info', '--wide', str(path)], text=True)
        needs = re.search(r'Version needs section[^\n]*\n(.*?)(?=\nVersion .* section|\Z)', versions, re.S)
        if needs:
            for major, minor in re.findall(r'Name:\s+GLIBC_(\d+)\.(\d+)', needs[1]):
                if (int(major), int(minor)) > (2, 36):
                    raise ValueError(f'glibc requirement exceeds private runtime 2.36: {path}')
        dynamic = subprocess.check_output(['readelf', '-dW', str(path)], text=True)
        for needed in re.findall(r'\(NEEDED\).*?\[(.*?)\]', dynamic):
            if needed not in libraries:
                errors.append(f'Missing dependency {needed} of {path}')
        if '(NEEDED)' in dynamic and str(path) != str(root / LOADER.lstrip('/')):
            if PREFIX + '/runtime/usr/lib/x86_64-linux-gnu' not in dynamic:
                errors.append(f'Missing private runtime search path: {path}')
        count += 1
    if errors:
        raise ValueError('\n'.join(errors))
    if count < 3:
        raise ValueError('Desktop, CLI and QPDF ELF payloads required')
    print(f'Private-runtime architecture/interpreter/dependency gate passed: {count} ELF files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    verify(parser.parse_args().root)

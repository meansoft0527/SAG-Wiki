import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


exporter = module('export_uos20', 'export-uos20-flatpak.py')
stager = module('stage_uos20', 'stage-uos20-flatpak.py')


class UosFlatpakTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='uos package test ')
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.bin = self.directory / 'bin'
        self.bin.mkdir()
        self.log = self.directory / 'calls.jsonl'
        commands = {
            'uname': 'case "$1" in -s) echo Linux;; -m) echo "${TEST_ARCH:-x86_64}";; *) echo 4.19.0;; esac',
            'getconf': 'echo "glibc 2.28"',
            'id': 'echo 1000',
            'dpkg': 'if [ "$1" = --print-architecture ]; then echo amd64; else awk -v v="$2" \'BEGIN {split(v,a,"."); exit !(a[1]>1 || (a[1]==1 && a[2]>=14))}\'; fi',
        }
        for name, source in commands.items():
            self.executable(name, '#!/bin/sh\n' + source + '\n')
        self.executable('flatpak', '''#!/usr/bin/env python3
import json, os, sys
with open(os.environ['TEST_FLATPAK_LOG'], 'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')
if '--version' in sys.argv: print('Flatpak '+os.environ.get('TEST_FLATPAK_VERSION','1.14.0'))
elif '--supported-arches' in sys.argv: print('x86_64')
elif 'run' in sys.argv: print('{"version":"0.3.11","channel":"release"}')
''')
        self.executable('sha256sum', '''#!/usr/bin/env python3
import hashlib, pathlib, sys
for line in pathlib.Path(sys.argv[2]).read_text().splitlines():
 digest, name = line.split('  ',1)
 if hashlib.sha256(pathlib.Path(name).read_bytes()).hexdigest()!=digest: sys.exit(1)
''')
        self.env = {**os.environ, 'PATH': str(self.bin) + os.pathsep + os.environ['PATH'],
                    'TEST_FLATPAK_LOG': str(self.log)}

    def executable(self, name, source):
        file = self.bin / name
        file.write_text(source)
        file.chmod(0o755)

    def check(self, **changes):
        return subprocess.run(['sh', str(ROOT / 'scripts/check-uos20-x64.sh')],
                              env={**self.env, **changes}, capture_output=True, text=True)

    def test_uos20_glibc_228_passes_without_host_webkit(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('glibc 2.28', result.stdout)
        self.assertNotIn('libwebkit2gtk-4.1-0', result.stdout)

    def test_rejects_arm_and_an_old_flatpak_client(self):
        for change in ({'TEST_ARCH': 'aarch64'}, {'TEST_FLATPAK_VERSION': '1.2.5'}):
            with self.subTest(change=change):
                self.assertNotEqual(self.check(**change).returncode, 0)

    def test_host_launcher_preserves_arguments_data_directory_and_working_directory(self):
        result = subprocess.run(['sh', str(ROOT / 'packaging/flatpak/sag-host-cli.sh'),
                                 'add', '中文 path/file.md'], cwd=self.directory,
                                env={**self.env, 'SAG_DATA_DIR': '/home/test/知识库 data'},
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        args = json.loads(self.log.read_text().splitlines()[-1])
        self.assertEqual(args[-3:], ['com.sag.desktop', 'add', '中文 path/file.md'])
        self.assertIn('--env=SAG_DATA_DIR=/home/test/知识库 data', args)
        self.assertIn('--cwd=' + str(self.directory.resolve()), args)

    def kit(self):
        kit = self.directory / 'offline kit'
        kit.mkdir()
        shutil.copy2(ROOT / 'scripts/check-uos20-x64.sh', kit)
        shutil.copy2(ROOT / 'packaging/flatpak/install-uos20-x64.sh', kit)
        (kit / 'runtime-org.gnome.Platform-x86_64-51.flatpak').write_bytes(b'runtime')
        (kit / 'app-com.sag.desktop.flatpak').write_bytes(b'app')
        files = list(kit.iterdir())
        (kit / 'SHA256SUMS.txt').write_text(''.join(
            f'{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n' for file in files))
        return kit

    def test_offline_installer_imports_local_runtime_before_app_without_dependency_downloads(self):
        kit = self.kit()
        result = subprocess.run(['sh', str(kit / 'install-uos20-x64.sh')], env=self.env,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        installs = [call for call in calls if call[0] == 'install']
        self.assertEqual(len(installs), 2)
        self.assertTrue(installs[0][-1].startswith('./runtime-'))
        self.assertEqual(installs[1][-1], './app-com.sag.desktop.flatpak')
        for call in installs:
            self.assertIn('--no-deps', call)
            self.assertIn('--no-related', call)

    def test_corrupted_bundle_stops_before_any_installation(self):
        kit = self.kit()
        (kit / 'app-com.sag.desktop.flatpak').write_bytes(b'corrupted')
        result = subprocess.run(['sh', str(kit / 'install-uos20-x64.sh')], env=self.env,
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        self.assertFalse(any(call[0] == 'install' for call in calls))

    def test_runtime_selection_excludes_sdks_and_partially_installed_locales(self):
        refs = exporter.runtime_refs('org.gnome.Platform\tx86_64\t51\n'
            'org.freedesktop.Platform.GL.default\tx86_64\t26.08\n'
            'org.gnome.Platform.Locale\tx86_64\t51\norg.gnome.Sdk\tx86_64\t51')
        self.assertEqual(len(refs), 2)
        for invalid in ('runtime/org.gnome.Platform/aarch64/51',
                        'runtime/org.gnome.Platform/x86_64/..', ''):
            with self.assertRaises(ValueError):
                exporter.runtime_refs(invalid)

    def test_staging_preserves_executable_modes_and_rejects_escaping_resource_paths(self):
        source = self.directory / 'resources'
        (source / 'bin').mkdir(parents=True)
        binary = source / 'bin/sag'
        binary.write_bytes(b'\x7fELF-placeholder')
        binary.chmod(0o755)
        target = self.directory / 'payload'
        stager.copy_resources(source, target, ['bin/sag'])
        self.assertTrue(os.access(target / 'bin/sag', os.X_OK))
        for name in ('../../secret', '/etc/passwd', 'bin/*'):
            with self.assertRaises(ValueError):
                stager.copy_resources(source, target, [name])

    def test_exported_archive_contains_runtime_checksums_and_source_provenance(self):
        deploy = self.directory / 'installation/runtime/org.gnome.Platform/x86_64/51/commit/files'
        deploy.mkdir(parents=True)
        repo = self.directory / 'installation/repo'
        repo.mkdir()
        (repo / 'config').write_text('[core]')
        metadata = self.directory / 'build.json'
        metadata.write_text(json.dumps({'version': '0.3.11', 'source_dirty': False,
                                        'source_commit': 'a' * 40}))

        def command(*args):
            if args[1] == 'list':
                return 'org.gnome.Platform\tx86_64\t51'
            if '--show-location' in args:
                return str(deploy)
            return 'b' * 64

        def bundle(args, **kwargs):
            Path(args[-3]).write_bytes(b'flatpak-bundle')

        output = self.directory / 'release'
        with patch.object(exporter, 'command', command), patch.object(exporter.subprocess, 'run', bundle):
            exporter.export(output, repo, metadata)
        archive = next(output.glob('*.tar.gz'))
        with tarfile.open(archive) as tar:
            names = tar.getnames()
            self.assertTrue(any('/runtime-org.gnome.Platform-' in name for name in names))
            name = next(name for name in names if name.endswith('/metadata-uos20-x64.json'))
            recorded = json.load(tar.extractfile(name))
            self.assertEqual(recorded['source_commit'], 'a' * 40)
            self.assertEqual(recorded['runtime_bundles'][0]['commit'], 'b' * 64)
            self.assertTrue(any(name.endswith('/SHA256SUMS.txt') for name in names))


if __name__ == '__main__':
    unittest.main()

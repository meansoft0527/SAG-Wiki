"""Exercise prerequisite decisions without requiring a Linux host."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PrerequisitesTest(unittest.TestCase):
    def check_system(self, **changes):
        with tempfile.TemporaryDirectory() as temporary:
            scripts = {
                'uname': 'if [ "$1" = -s ]; then echo "${TEST_OS:-Linux}"; else echo "${TEST_ARCH:-aarch64}"; fi',
                'getconf': 'echo "glibc ${TEST_GLIBC:-2.36}"',
                'dpkg': 'if [ "$1" = --print-architecture ]; then echo "${TEST_DPKG_ARCH:-arm64}"; else awk -v v="$2" \'BEGIN {split(v,a,"."); exit !(a[1]>2 || (a[1]==2 && a[2]>=36))}\'; fi',
                'dpkg-query': 'if [ "$3" = "$TEST_MISSING" ]; then exit 1; fi; echo "install ok installed"',
            }
            for name, script in scripts.items():
                path = Path(temporary) / name
                path.write_text('#!/bin/sh\n' + script + '\n')
                path.chmod(0o755)
            env = {**os.environ, 'PATH': temporary + os.pathsep + os.environ['PATH'], **changes}
            return subprocess.run(['sh', str(ROOT / 'scripts/check-linux-arm64.sh')],
                                  env=env, capture_output=True, text=True)

    def test_suitable_arm64_system(self):
        result = self.check_system()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Actual UOS desktop operation still requires validation', result.stdout)

    def test_rejects_unsupported_hosts_and_old_runtime(self):
        for change in ({'TEST_OS': 'Darwin'}, {'TEST_ARCH': 'x86_64'},
                       {'TEST_DPKG_ARCH': 'armhf'}, {'TEST_GLIBC': '2.28'},
                       {'TEST_MISSING': 'libwebkit2gtk-4.1-0'},
                       {'TEST_MISSING': 'libayatana-appindicator3-1'}):
            with self.subTest(change=change):
                result = self.check_system(**change)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('FAIL:', result.stdout)


if __name__ == '__main__':
    unittest.main()

"""Negative gates for the self-contained UOS compatibility runtime."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('private_runtime', ROOT / 'scripts/verify-uos20-private-runtime.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RuntimeGateTests(unittest.TestCase):
    def payload(self, root):
        app = root / 'usr/lib/sag-wiki'
        app.mkdir(parents=True)
        path = app / 'desktop'
        path.write_bytes(b'\x7fELF\x02\x01' + b'\0' * 12 + b'\x3e\0')
        return path

    def test_empty_payload_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, 'payloads required'):
                module.verify(Path(temp))

    def test_host_interpreter_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.payload(root)
            with patch.object(module.subprocess, 'check_output', return_value='[Requesting program interpreter: /lib64/ld-linux-x86-64.so.2]'):
                with self.assertRaisesRegex(ValueError, 'Host interpreter'):
                    module.verify(root)

    def test_newer_glibc_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.payload(root)
            with patch.object(module.subprocess, 'check_output', side_effect=['', 'Version needs section\n Name: GLIBC_2.38\n']):
                with self.assertRaisesRegex(ValueError, 'exceeds private runtime'):
                    module.verify(root)

    def test_missing_dependency_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.payload(root)
            with patch.object(module.subprocess, 'check_output', side_effect=['', '', '(NEEDED) Shared library: [libmissing.so]']):
                with self.assertRaisesRegex(ValueError, 'Missing dependency libmissing.so'):
                    module.verify(root)


if __name__ == '__main__':
    unittest.main()

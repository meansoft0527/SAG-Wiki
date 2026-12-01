import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('uos_native', ROOT / 'scripts/verify-uos20-native-abi.py')
abi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abi)


class NativeAbiTest(unittest.TestCase):
    def test_rejects_the_previous_glibc_236_baseline(self):
        for required in ('GLIBC_2.29', 'GLIBC_2.36', 'GLIBC_ABI_DT_RELR', 'GLIBC_PRIVATE'):
            with self.subTest(required=required), self.assertRaises(ValueError):
                abi.check_versions(f"Version needs section '.gnu.version_r' contains 1 entry:\n Name: {required}\n", '2.28')

    def test_accepts_228_needs_without_confusing_exported_definitions(self):
        abi.check_versions("Version needs section '.gnu.version_r' contains 2 entries:\n Name: GLIBC_2.17\n Name: GLIBC_2.28\n", '2.28')
        abi.check_versions("Version definition section '.gnu.version_d' contains 1 entry:\n Name: GLIBC_2.36\n", '2.28')

    def test_rejects_arm64_and_non_elf_headers(self):
        header = bytearray(20)
        header[:6] = b'\x7fELF\x02\x01'
        header[18:20] = (62).to_bytes(2, 'little')
        abi.check_header(header, 62)
        header[18:20] = (183).to_bytes(2, 'little')
        with self.assertRaises(ValueError):
            abi.check_header(header, 62)
        with self.assertRaises(ValueError):
            abi.check_header(b'not-an-ELF', 62)

    def test_empty_or_unbuilt_package_does_not_pass(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            abi.verify(Path(directory))


if __name__ == '__main__':
    unittest.main()

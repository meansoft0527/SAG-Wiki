"""Fail closed when a purported complete offline delivery omits a component."""
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("offline_resources", ROOT / "scripts/stage_uos20_offline_resources.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class OfflineResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "inputs"
        self.output = self.root / "output"
        self.model = self.source / "local-model"
        for name in ["python/bin/python3.12", "python/lib/python3.12/site-packages/torch/lib/libtorch_cpu.so",
                     "python/lib/python3.12/site-packages/transformers/__init__.py", "local_decision.py",
                     "local_reranker.py", "bge/config.json", "bge/tokenizer.json", "bge/tokenizer_config.json",
                     "bge/model.safetensors"]:
            file = self.model / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b"fixture")
        self.defaults = self.model / "intranet-defaults.json"
        self.defaults.write_text(json.dumps({"schema": 1, "answer_url": "http://127.0.0.1:7000/v1", "answer_model": "deepseek"}))
        tool = module.component_tool()
        packages, models, binaries = [self.root / name for name in ("packages", "models", "bin")]
        for directory in (packages, models, binaries):
            directory.mkdir()
        (binaries / "ffmpeg").write_bytes(b"fixture FFmpeg")
        lock = self.root / "requirements.txt"
        lock.write_text("fixture==1\n")
        for profile in ("documents", "media"):
            tool.assemble(SimpleNamespace(output=self.source / "components" / ("docling-" + profile),
                python_runtime=self.model / "python", site_packages=packages, models=models,
                media_bin=binaries, profile=profile, platform="linux-x86_64", autoinstall=True,
                requirements_lock=lock, compile_bytecode=False))

    def test_all_components_and_relocated_bytes_are_covered(self):
        metadata = module.stage(self.source, self.output)
        self.assertFalse(metadata["credentials_bundled"])
        payload = self.output / "components/docling-media/python/bin/python3.12"
        payload.write_bytes(b"relocated interpreter fixture")
        module.refresh_relocated_manifests(self.output)
        tool = module.component_tool()
        tool.verify(self.output / "components/docling-documents")
        tool.verify(self.output / "components/docling-media")
        self.assertTrue((self.output / "offline-model-manifest.json").is_file())

    def test_missing_media_or_corrupted_model_is_rejected_before_destination(self):
        file = self.source / "components/docling-media/python/bin/python3.12"
        file.unlink()
        with self.assertRaises((OSError, ValueError)):
            module.stage(self.source, self.output)
        self.assertFalse(self.output.exists())

    def test_deployment_secrets_cannot_enter_the_release(self):
        settings = json.loads(self.defaults.read_text())
        settings["api_key"] = "fixture-private-key"
        self.defaults.write_text(json.dumps(settings))
        with self.assertRaisesRegex(ValueError, "never credentials"):
            module.stage(self.source, self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()

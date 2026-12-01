"""Stage complete Linux offline components before private ELF relocation."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
from urllib.parse import urlsplit


def component_tool():
    spec = importlib.util.spec_from_file_location(
        "offline_component_packager", Path(__file__).with_name("package-docling-component.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stage(source, resources):
    source = source.resolve(strict=True)
    tool = component_tool()
    model = source / "local-model"
    tool.validate_source(model)
    for name in ["python/bin/python3.12", "python/lib/python3.12/site-packages/torch/lib/libtorch_cpu.so",
                 "python/lib/python3.12/site-packages/transformers/__init__.py",
                 "local_decision.py", "local_reranker.py", "bge/config.json",
                 "bge/tokenizer.json", "bge/tokenizer_config.json", "bge/model.safetensors"]:
        if not (model / name).is_file():
            raise ValueError(f"Incomplete Linux offline model runtime: {name}")
    defaults = json.loads((model / "intranet-defaults.json").read_text())
    if set(defaults) != {"schema", "answer_url", "answer_model"} or defaults["schema"] != 1:
        raise ValueError("Offline defaults may contain only schema, URL and model; never credentials")
    url = urlsplit(defaults["answer_url"])
    if (url.scheme not in ("http", "https") or not url.hostname or url.username or url.password
            or url.query or url.fragment or not defaults["answer_model"].strip()):
        raise ValueError("Invalid offline intranet model defaults")
    # Validate every component before writing any destination.
    for profile in ("documents", "media"):
        directory = source / "components" / ("docling-" + profile)
        manifest = tool.verify(directory)
        if manifest["profile"] != profile or manifest["platform"] != "linux-x86_64":
            raise ValueError(f"Incorrect Linux offline component identity: {profile}")
        if not (directory / "offline-autoinstall").is_file():
            raise ValueError(f"Offline component lacks automatic preparation marker: {profile}")
    if (resources / "local-model").exists() or (resources / "components").exists():
        raise ValueError("Refusing to replace existing resource payloads")
    shutil.copytree(model, resources / "local-model", symlinks=False,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for profile in ("documents", "media"):
        name = "docling-" + profile
        shutil.copytree(source / "components" / name, resources / "components" / name, symlinks=False)
    return {"mode": "offline-install-intranet-model", "model": defaults["answer_model"],
            "profiles": ["documents", "media"], "credentials_bundled": False}


def refresh_relocated_manifests(resources):
    """Record the shipped bytes after patchelf, then verify the complete tree."""
    tool = component_tool()
    for directory in sorted((resources / "components").iterdir()):
        path = directory / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["files"] = [
            {"path": item.relative_to(directory).as_posix(), "size": item.stat().st_size,
             "sha256": tool.digest(item)} for item in tool.payload_files(directory)
        ]
        path.write_text(json.dumps(manifest, indent=2) + "\n")
        tool.verify(directory)
    # Cover local-model resources too, including deployment defaults but no keys.
    model = resources / "local-model"
    manifest = []
    for item in sorted(model.rglob("*")):
        if item.is_file():
            value = hashlib.sha256()
            with item.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    value.update(block)
            manifest.append({"path": item.relative_to(model).as_posix(),
                             "size": item.stat().st_size, "sha256": value.hexdigest()})
    (resources / "offline-model-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

#!/usr/bin/env python3
"""Stage a Windows BGE runtime with the pinned compatible NumPy wheel, offline."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from zipfile import ZipFile

# PyPI's CPython 3.12 Windows x64 wheel, verified against its published digest.
NUMPY_WHEEL = "numpy-2.3.5-cp312-cp312-win_amd64.whl"
NUMPY_SHA256 = "86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa"
PINNED = {"numpy": "2.3.5", "torch": "2.9.1+cpu", "transformers": "4.57.6", "sentencepiece": "0.2.1"}


def stage(base, wheel, output):
    base = base.resolve(strict=True)
    wheel = wheel.resolve(strict=True)
    if output.exists():
        raise ValueError("Refusing to replace an existing staged runtime")
    if wheel.name != NUMPY_WHEEL or hashlib.sha256(wheel.read_bytes()).hexdigest() != NUMPY_SHA256:
        raise ValueError("Expected the hash-verified NumPy 2.3.5 CPython 3.12 Windows x64 wheel")
    for required in ["python/python.exe", "bge/model.safetensors"]:
        if not (base / required).is_file():
            raise ValueError(f"Missing base runtime file: {required}")
    packages = base / "python/Lib/site-packages"
    for name, version in PINNED.items():
        if name != "numpy" and not (packages / f"{name}-{version}.dist-info/METADATA").is_file():
            raise ValueError(f"Base runtime must contain {name}=={version}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bge-staging-", dir=output.parent) as temporary:
        root = Path(temporary) / "runtime"
        shutil.copytree(base / "python", root / "python", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copytree(base / "bge", root / "bge")
        target = root / "python/Lib/site-packages"
        # Remove every old NumPy distribution in this new isolated stage only.
        for old in [target / "numpy", target / "numpy.libs", *target.glob("numpy-*.dist-info")]:
            if old.exists():
                shutil.rmtree(old)
        with ZipFile(wheel) as archive:
            for entry in archive.infolist():
                path = PurePosixPath(entry.filename)
                if path.is_absolute() or ".." in path.parts or "\\" in entry.filename or ":" in entry.filename:
                    raise ValueError("Unsafe NumPy wheel entry")
            archive.extractall(target)
        if "cp312-cp312-win_amd64" not in (target / "numpy-2.3.5.dist-info/WHEEL").read_text():
            raise ValueError("Staged NumPy has an incompatible ABI")
        metadata = {"schema": 1, "platform": "windows-x86_64", "dependencies": PINNED,
                    "numpy_wheel": NUMPY_WHEEL, "numpy_sha256": NUMPY_SHA256}
        (root / "runtime-lock.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
        root.rename(output)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--numpy-wheel", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(stage(args.base, args.numpy_wheel, args.output).resolve())

#!/usr/bin/env python3
"""Add verified offline resources to a compiled native DEB without recompiling.

The desktop, CLI and QPDF bytes must stay identical to the source DEB. Every
new ELF is relocated to the same private ABI before component hashes are made.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

import stage_uos20_offline_resources as offline


def compose(base, resources, output):
    spec = importlib.util.spec_from_file_location("native_packager", Path(__file__).with_name("package-uos20-native.py"))
    native = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(native)
    checksum = base.with_name(base.name + ".sha256")
    expected = checksum.read_text().split()[0]
    if len(expected) != 64 or native.file_digest(base) != expected:
        raise ValueError("Base native DEB checksum mismatch")
    if output.exists():
        raise ValueError("Refusing to replace an existing offline output")
    output.mkdir(parents=True)
    root = output / "native-root"
    subprocess.run(["dpkg-deb", "-R", str(base), str(root)], check=True)
    app = root / native.PREFIX.lstrip("/")
    destination = app / "usr/lib/SAG Wiki"
    executables = [app / "usr/bin/sag-desktop", destination / "bin/sag", destination / "bin/qpdf/bin/qpdf"]
    before = {str(path.relative_to(root)): native.file_digest(path) for path in executables}
    details = offline.stage(resources, destination)
    new_elfs = []
    for name in ("local-model", "components"):
        new_elfs.extend(native.relocate_elfs(destination / name, root))
    offline.refresh_relocated_manifests(destination)
    after = {str(path.relative_to(root)): native.file_digest(path) for path in executables}
    if before != after:
        raise ValueError("Offline composition changed a native application executable")
    launcher = root / "usr/bin/sag-desktop"
    launcher.write_text(launcher.read_text().replace("base=/usr/lib/sag-wiki",
                        "export SAG_UOS_OFFLINE=1\nbase=/usr/lib/sag-wiki"))
    metadata_path = app / "build.json"
    metadata = json.loads(metadata_path.read_text())
    metadata.update({"offline_delivery": details, "native_executable_sha256": before,
                     "base_deb_sha256": expected,
                     "packaging_commit": native.run("git", "rev-parse", "HEAD")})
    metadata["elf_files"] = sorted(set(metadata["elf_files"] + new_elfs))
    metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
    control = root / "DEBIAN/control"
    version = metadata["version"]
    text = control.read_text()
    text = text.replace("Version: " + version + "\n", "Version: " + version + "+uos20offline.1\n")
    control.write_text(text)
    subprocess.run(["python3", str(Path(__file__).with_name("verify-uos20-private-runtime.py")), str(root)], check=True)
    artifact = output / f"SAG-Wiki-{version}-UOS20-amd64-Offline.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "-z1", "--uniform-compression", "--build",
                    str(root), str(artifact)], check=True)
    members = subprocess.check_output(["ar", "t", str(artifact)], text=True).splitlines()
    if members != ["debian-binary", "control.tar.xz", "data.tar.xz"]:
        raise ValueError("Offline DEB uses an unsupported archive format")
    artifact.with_name(artifact.name + ".sha256").write_text(native.file_digest(artifact) + "  " + artifact.name + "\n")
    shutil.copy2(metadata_path, output / "build.json")
    shutil.copy2(app / "runtime-packages.txt", output / "runtime-packages.txt")
    print(artifact)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--resources", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    compose(args.base.resolve(), args.resources.resolve(), args.output.resolve())

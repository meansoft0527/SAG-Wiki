#!/usr/bin/env python3
"""Make bounded release assets and an offline-only installer for a large DEB."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def split(artifact, output, chunk_bytes=1800 * 1024 * 1024):
    if not re.fullmatch(r"SAG-Wiki-[A-Za-z0-9._+-]+\.deb", artifact.name):
        raise ValueError("Unexpected offline artifact name")
    if output.exists() or chunk_bytes <= 0:
        raise ValueError("Use a new output directory and a positive part size")
    output.mkdir(parents=True)
    parts = []
    with artifact.open("rb") as source:
        number = 1
        while block := source.read(min(chunk_bytes, 1024 * 1024)):
            part = output / f"{artifact.name}.part{number:02d}"
            remaining = chunk_bytes - len(block)
            with part.open("wb") as target:
                target.write(block)
                while remaining:
                    block = source.read(min(remaining, 1024 * 1024))
                    if not block:
                        break
                    target.write(block)
                    remaining -= len(block)
            parts.append(part)
            number += 1
    if not parts:
        raise ValueError("Offline DEB is empty")
    sums = "".join(f"{digest(part)}  {part.name}\n" for part in parts)
    checker = Path(__file__).with_name("check-uos20-native.sh")
    shutil.copy2(checker, output / checker.name)
    sums += f"{digest(checker)}  {checker.name}\n"
    (output / "SHA256SUMS.txt").write_text(sums)
    names = " ".join(f'"{part.name}"' for part in parts)
    installer = f'''#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
sha256sum -c SHA256SUMS.txt
sh ./check-uos20-native.sh
cache_root=${{XDG_CACHE_HOME:-"$HOME/.cache"}}
mkdir -p "$cache_root"
work=$(mktemp -d "$cache_root/sag-uos-offline.XXXXXX")
trap 'rm -rf -- "$work"' EXIT HUP INT TERM
assembled="$work/{artifact.name}"
cat {names} > "$assembled"
printf '%s  %s\\n' '{digest(artifact)}' "$assembled" | sha256sum -c -
if [ "$(id -u)" -eq 0 ]; then
    dpkg -i "$assembled"
else
    sudo dpkg -i "$assembled"
fi
printf '%s\\n' '安装完成。请从应用菜单打开 SAG Wiki，首次运行在模型设置中填写内网 API Key。'
'''
    (output / "install-offline.sh").write_text(installer)
    (output / "install-offline.sh").chmod(0o755)
    with (output / "SHA256SUMS.txt").open("a") as stream:
        stream.write(f"{digest(output / 'install-offline.sh')}  install-offline.sh\n")
    (output / "离线安装说明.txt").write_text(
        "将本发布中的全部 .part 文件、SHA256SUMS.txt、check-uos20-native.sh、install-offline.sh 拷贝到同一目录。\n"
        "在 UOS 普通用户终端进入此目录，执行：sh install-offline.sh\n"
        "脚本校验全部分卷，在用户缓存目录重组 DEB，再调用本机 dpkg；不会联网或下载依赖。\n"
        "应用首次准备随包文档和音视频组件时，请等待校验与模型自检完成。\n"
        "内网问答服务地址和模型已预设；API Key 仅在目标机应用设置中填写，不包含在交付文件中。\n",
        encoding="utf-8")
    return parts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    split(args.artifact.resolve(), args.output.resolve())

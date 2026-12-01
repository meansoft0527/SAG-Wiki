#!/bin/sh
set -eu
directory=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ "$(id -u)" = 0 ]; then
  echo 'Run this installer as the desktop user, without sudo.' >&2
  exit 1
fi
cd "$directory"
sha256sum -c SHA256SUMS.txt
sh "$directory/check-uos20-x64.sh"
found=0
for runtime in ./runtime-*.flatpak; do
  [ -f "$runtime" ] || continue
  found=1
  # Every runtime and extension is a local bundle. Do not fetch dependencies.
  flatpak install --user --bundle --no-deps --no-related --or-update -y "$runtime"
done
if [ "$found" -ne 1 ]; then
  echo 'Runtime bundles are missing; extract the complete offline kit.' >&2
  exit 1
fi
flatpak install --user --bundle --no-deps --no-related --or-update -y ./app-com.sag.desktop.flatpak
flatpak run --user --branch=uos20-x64 --command=sag-cli com.sag.desktop --build-info
echo 'Installed. Start SAG Wiki from the application menu or run:'
echo 'flatpak run --user --branch=uos20-x64 com.sag.desktop'

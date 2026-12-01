#!/bin/sh
if [ -n "${SAG_DATA_DIR:-}" ]; then
  exec flatpak run --user --command=sag-cli --branch=uos20-x64 --cwd="$PWD" --env="SAG_DATA_DIR=$SAG_DATA_DIR" com.sag.desktop "$@"
fi
if [ -n "${SAG_DESKTOP_DATA_DIR:-}" ]; then
  exec flatpak run --user --command=sag-cli --branch=uos20-x64 --cwd="$PWD" --env="SAG_DESKTOP_DATA_DIR=$SAG_DESKTOP_DATA_DIR" com.sag.desktop "$@"
fi
exec flatpak run --user --command=sag-cli --branch=uos20-x64 --cwd="$PWD" com.sag.desktop "$@"

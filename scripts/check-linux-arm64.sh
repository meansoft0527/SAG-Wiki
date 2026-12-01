#!/bin/sh
# Read-only runtime check; does not install packages or change repositories.
set -eu
failed=0
if [ "$(uname -s)" != Linux ]; then
  echo 'FAIL: This desktop package requires Linux ARM64.'
  exit 1
fi
if [ -r /etc/os-release ]; then
  # Print only OS identity; do not collect hostnames, users or credentials.
  sed -n '/^\(PRETTY_NAME\|VERSION_ID\|ID\)=/p' /etc/os-release
fi
arch=$(uname -m)
if [ "$arch" != aarch64 ] && [ "$arch" != arm64 ]; then
  echo "FAIL: CPU architecture is $arch; ARM64 is required."
  failed=1
fi
if ! command -v dpkg-query >/dev/null 2>&1; then
  echo 'FAIL: A Debian-compatible package manager is required.'
  exit 1
fi
if [ "$(dpkg --print-architecture)" != arm64 ]; then
  echo 'FAIL: The operating system must use arm64 packages.'
  failed=1
fi
glibc=$(getconf GNU_LIBC_VERSION 2>/dev/null | awk '{print $2}')
if [ -z "$glibc" ] || ! dpkg --compare-versions "$glibc" ge 2.36; then
  echo "FAIL: glibc ${glibc:-unknown}; this build requires glibc >= 2.36."
  failed=1
else
  echo "OK: glibc $glibc"
fi
for package in libgtk-3-0 libwebkit2gtk-4.1-0 libayatana-appindicator3-1 libxdo3 xdg-utils; do
  status=$(dpkg-query -W -f='${Status}' "$package" 2>/dev/null || true)
  if [ "$status" = 'install ok installed' ]; then
    echo "OK: $package"
  else
    echo "FAIL: Missing $package. Check availability in the official UOS repositories."
    failed=1
  fi
done
if [ "$failed" -ne 0 ]; then
  echo 'Not ready. Do not substitute WebKitGTK 4.0 or replace system glibc manually.'
  exit 1
fi
echo 'Runtime prerequisites passed. Actual UOS desktop operation still requires validation.'

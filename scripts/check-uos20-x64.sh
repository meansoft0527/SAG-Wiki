#!/bin/sh
# Read-only prerequisites for the UOS 20 x64 Flatpak package.
set -eu
failed=0
if [ "$(uname -s)" != Linux ]; then
  echo 'FAIL: Run this check on the target UOS/Linux computer.'
  exit 1
fi
if [ -r /etc/os-release ]; then
  sed -n '/^\(PRETTY_NAME\|VERSION_ID\|ID\)=/p' /etc/os-release
fi
echo "Kernel: $(uname -r)"
if [ "$(uname -m)" != x86_64 ]; then
  echo 'FAIL: This package requires x86_64 / amd64, not ARM64.'
  failed=1
fi
if command -v dpkg >/dev/null 2>&1; then
  if [ "$(dpkg --print-architecture)" != amd64 ]; then
    echo 'FAIL: The OS package architecture must be amd64.'
    failed=1
  fi
else
  echo 'FAIL: Expected the Debian-compatible UOS package manager.'
  failed=1
fi
getconf GNU_LIBC_VERSION 2>/dev/null || true
# Host WebKitGTK 4.1 and a newer host glibc are deliberately not required.
echo 'INFO: WebKitGTK and application glibc are supplied inside the Flatpak runtime.'
if command -v flatpak >/dev/null 2>&1; then
  version=$(flatpak --version | awk '{print $2}')
  echo "Flatpak: $version"
  if ! dpkg --compare-versions "$version" ge 1.14; then
    echo 'FAIL: This packaging workflow requires Flatpak >= 1.14; check the official UOS repositories.'
    failed=1
  fi
  echo 'Supported Flatpak architectures:'
  flatpak --supported-arches
else
  echo 'FAIL: Flatpak is not installed. Ask the administrator to install it from the official UOS repositories.'
  failed=1
fi
if [ "$failed" -ne 0 ]; then
  echo 'Prerequisites incomplete. Do not replace system glibc or add another distribution repository.'
  exit 1
fi
echo 'Host prerequisites passed. Runtime installation and UOS device acceptance remain to be checked.'

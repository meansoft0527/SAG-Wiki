#!/bin/sh
# Read-only host checks for the private-runtime native DEB, not the Flatpak prototype.
set -eu
failed=0
[ "$(uname -s)" = Linux ] || { echo 'FAIL: run on Linux/UOS'; exit 1; }
[ "$(uname -m)" = x86_64 ] || { echo 'FAIL: amd64 CPU required'; failed=1; }
command -v dpkg >/dev/null 2>&1 || { echo 'FAIL: Debian package manager required'; exit 1; }
[ "$(dpkg --print-architecture)" = amd64 ] || { echo 'FAIL: amd64 userspace required'; failed=1; }
glibc=$(getconf GNU_LIBC_VERSION | awk '{print $2}')
echo "Host glibc: $glibc; kernel: $(uname -r)"
dpkg --compare-versions "$glibc" ge 2.28 || { echo 'FAIL: host glibc >= 2.28 required'; failed=1; }
kernel=$(uname -r | cut -d- -f1)
dpkg --compare-versions "$kernel" ge 4.19 || { echo 'FAIL: kernel >= 4.19 required'; failed=1; }
if [ -r /proc/sys/kernel/unprivileged_userns_clone ] && [ "$(cat /proc/sys/kernel/unprivileged_userns_clone)" = 0 ]; then
    echo 'FAIL: unprivileged user namespaces disabled; WebKit sandbox cannot start'
    failed=1
fi
command -v xdg-open >/dev/null 2>&1 || { echo 'FAIL: xdg-utils required'; failed=1; }
if [ "$failed" -ne 0 ]; then
    echo 'Host checks failed. Do not replace system glibc or disable the WebKit sandbox.'
    exit 1
fi
echo 'Static host checks passed. Actual namespace creation, desktop and physical UOS acceptance still required.'

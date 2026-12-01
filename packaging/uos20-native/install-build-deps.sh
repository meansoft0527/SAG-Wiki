#!/bin/sh
set -eu
# A failed BuildKit RUN must not discard all downloaded packages.
rm -f /etc/apt/apt.conf.d/docker-clean
mkdir -p /var/cache/apt/archives/partial
chown _apt:root /var/cache/apt/archives/partial
sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources
apt-get -o Acquire::Retries=5 update
apt-get --yes --print-uris --no-install-recommends install "$@" |
    sed -n "s/^'\([^']*\)' \([^ ]*\) [0-9]* \(.*\)$/\1 \2 \3/p" > /tmp/sag-build-downloads
# Best-effort parallel prefetch. apt's final install is authoritative and verifies
# every cached package against its signed index, retrying any incomplete download.
xargs -r -n 3 -P 8 sh -c '
    target="/var/cache/apt/archives/$2"
    [ ! -s "$target" ] || exit 0
    /usr/lib/apt/apt-helper -o Acquire::Retries=5 download-file "$1" "/var/cache/apt/archives/partial/$2" "$3" &&
    mv "/var/cache/apt/archives/partial/$2" "$target"
' _ < /tmp/sag-build-downloads || true
apt-get -o Acquire::Retries=5 install -y --no-install-recommends "$@"
rm -rf /var/lib/apt/lists/* /tmp/sag-build-downloads

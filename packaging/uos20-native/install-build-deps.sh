#!/bin/sh
set -eu
# Preserve downloads when a BuildKit RUN needs retrying after a network error.
rm -f /etc/apt/apt.conf.d/docker-clean
mkdir -p /var/cache/apt/archives/partial
chown _apt:root /var/cache/apt/archives/partial
sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources
apt-get -o Acquire::Retries=5 update
apt-get -o Acquire::Retries=5 install -y --no-install-recommends "$@"
rm -rf /var/lib/apt/lists/*

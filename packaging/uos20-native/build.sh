#!/bin/sh
set -eu
[ "${SAG_UOS20_ISOLATED_BUILD:-}" = 1 ] || { echo 'Use an isolated source copy with SAG_UOS20_ISOLATED_BUILD=1' >&2; exit 1; }
[ "$(uname -m)" = x86_64 ] || { echo 'amd64 builder required' >&2; exit 1; }
test -d /runtime-root/usr/lib
python3 -m unittest discover -s tests -p 'uos20_*test.py'
npm ci
npm run tauri -- build --ci --no-bundle --target x86_64-unknown-linux-gnu
cargo test --release --locked --manifest-path cli/Cargo.toml --target x86_64-unknown-linux-gnu --test bootstrap --test install
python3 scripts/package-uos20-native.py --runtime /runtime-root --target /target/x86_64-unknown-linux-gnu/release/sag-desktop
python3 scripts/verify-uos20-private-runtime.py release-artifacts/uos20-native/native-root

import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {readdirSync} from 'node:fs';
import {resolve, join} from 'node:path';

assert.equal(process.platform, 'linux', 'Build this package on Linux ARM64, not macOS or Windows');
assert.equal(process.arch, 'arm64', 'Use a native ARM64 builder so the CLI and QPDF match the desktop');
const target = 'aarch64-unknown-linux-gnu';
const env = {...process.env, TAURI_ENV_TARGET_TRIPLE: target, TAURI_LINUX_AYATANA_APPINDICATOR: '1'};
function run(command, args) {
  const result = spawnSync(command, args, {env, stdio: 'inherit'});
  assert.equal(result.status, 0, `${command} failed: ${result.error?.message || result.status}`);
}
run('sh', ['scripts/check-linux-arm64.sh']);
run('npm', ['run', 'tauri', '--', 'build', '--target', target, '--bundles', 'deb']);
const directory = join(resolve(env.CARGO_TARGET_DIR || 'src-tauri/target'), target, 'release/bundle/deb');
const packages = readdirSync(directory).filter(name => name.endsWith('.deb'));
assert.equal(packages.length, 1, 'Expected exactly one DEB; remove stale bundle outputs before building');
run('python3', ['scripts/verify-linux-arm64.py', join(directory, packages[0])]);

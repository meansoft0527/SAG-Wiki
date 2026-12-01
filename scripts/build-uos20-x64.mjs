import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {resolve} from 'node:path';

assert.equal(process.platform, 'linux', 'Use a Linux x64 builder for the UOS 20 package');
assert.equal(process.arch, 'x64', 'This target is UOS 20 x86_64 / amd64');
const target = 'x86_64-unknown-linux-gnu';
const env = {...process.env, TAURI_ENV_TARGET_TRIPLE: target, TAURI_LINUX_AYATANA_APPINDICATOR: '1'};
const base = resolve('.cache/uos20-flatpak');
function run(command, args) {
  const result = spawnSync(command, args, {env, stdio: 'inherit'});
  assert.equal(result.status, 0, `${command} failed: ${result.error?.message || result.status}`);
}
run('npm', ['run', 'tauri', '--', 'build', '--ci', '--no-bundle', '--target', target]);
run('python3', ['scripts/stage-uos20-flatpak.py', '--output', `${base}/context`]);
run('flatpak', ['remote-add', '--user', '--if-not-exists', 'flathub', 'https://dl.flathub.org/repo/flathub.flatpakrepo']);
run('flatpak', ['install', '--user', '-y', 'flathub', 'org.gnome.Platform//51', 'org.gnome.Sdk//51']);
run('flatpak-builder', ['--user', '--arch=x86_64', '--install', '--force-clean', `--repo=${base}/repo`, `${base}/build`, `${base}/context/com.sag.desktop.json`]);
run('flatpak', ['run', '--user', '--branch=uos20-x64', '--command=sh', 'com.sag.desktop', '/app/libexec/sag-wiki/verify-runtime.sh']);
run('python3', ['scripts/export-uos20-flatpak.py', '--repository', `${base}/repo`, '--metadata', `${base}/context/payload/share/sag-wiki/build.json`]);

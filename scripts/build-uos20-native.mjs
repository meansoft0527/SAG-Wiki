import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdirSync} from 'node:fs';
import {resolve} from 'node:path';

// Build only in an isolated source checkout. Do not overwrite macOS CLI/resources.
assert.equal(process.platform, 'linux', 'Use the documented Docker builder and an isolated source copy');
assert.equal(process.arch, 'x64', 'UOS 20 native compatibility target requires amd64');
assert.equal(process.env.SAG_UOS20_ISOLATED_BUILD, '1', 'Explicit isolated build environment required');
mkdirSync(resolve('release-artifacts/uos20-native'), {recursive: true});
const result = spawnSync('sh', ['packaging/uos20-native/build.sh'], {stdio: 'inherit', env: process.env});
process.exitCode = result.status ?? 1;

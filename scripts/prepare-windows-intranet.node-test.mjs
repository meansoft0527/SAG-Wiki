import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtempSync, mkdirSync, readFileSync, realpathSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {test} from 'node:test';
import {intranetConfig} from './prepare-windows-intranet.mjs';

function fixture(t) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'sag-intranet-')));
  t.after(() => rmSync(root, {recursive: true, force: true}));
  const runtime = join(root, '模型 runtime');
  const doclingComponent = join(root, '文档 component');
  const put = (root, file, text = 'fixture') => {
    mkdirSync(dirname(join(root, file)), {recursive: true});
    writeFileSync(join(root, file), text);
  };
  for (const file of ['python/python.exe', 'python/python312.dll', 'python/python312._pth',
    'python/vcruntime140.dll', 'python/vcruntime140_1.dll', 'python/msvcp140.dll',
    'python/Lib/site-packages/torch/lib/torch_cpu.dll', 'python/Lib/site-packages/torch/lib/libiomp5md.dll',
    'python/Lib/site-packages/transformers/__init__.py',
    'python/Lib/site-packages/numpy-2.3.5.dist-info/METADATA',
    'bge/model.safetensors', 'bge/config.json', 'bge/tokenizer.json', 'bge/tokenizer_config.json']) put(runtime, file);
  put(runtime, 'runtime-lock.json', JSON.stringify({platform: 'windows-x86_64',
    dependencies: {numpy: '2.3.5', torch: '2.9.1+cpu', transformers: '4.57.6'},
    numpy_sha256: '86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa'}));
  const files = ['python/python.exe', 'site-packages/dependency.py', 'models/ocr.onnx'].map(path => {
    put(doclingComponent, path);
    return {path, size: 7, sha256: createHash('sha256').update('fixture').digest('hex')};
  });
  put(doclingComponent, 'manifest.json', JSON.stringify({schema: 1, platform: 'windows-x86_64',
    profile: 'documents', component_version: '2.140.0-documents.2', python: 'python/python.exe',
    site_packages: 'site-packages', models: 'models', files}));
  return {runtime, doclingComponent, put};
}

test('prepares verified companion OCR without inflating the NSIS executable', async t => {
  const args = fixture(t);
  const config = await intranetConfig(args);
  assert.equal(config.bundle.resources[`${args.runtime}/bge/`], 'local-model/bge/');
  assert.equal(config.bundle.resources[`${args.doclingComponent}/`], undefined);
  assert.equal(config.bundle.resources['../scripts/local_decision.py'], 'local-model/local_decision.py');
  assert.equal(config.bundle.windows.webviewInstallMode.type, 'offlineInstaller');
});

test('supports an explicitly bundled component and a native diagnostic', async t => {
  const args = fixture(t);
  const diagnosticExe = join(args.runtime, 'diagnostic.exe');
  writeFileSync(diagnosticExe, 'MZfixture');
  const config = await intranetConfig({...args, componentMode: 'bundled', diagnosticExe});
  assert.equal(config.bundle.resources[`${args.doclingComponent}/`], 'components/docling-documents/');
  assert.equal(config.bundle.resources[diagnosticExe], 'local-model/sag-bge-diagnostics.exe');
});

test('uses a staged WebView2 payload without resolving online installer metadata', async t => {
  const args = fixture(t);
  const webviewInstaller = join(args.runtime, 'webview.exe');
  writeFileSync(webviewInstaller, 'MZfixture');
  const config = await intranetConfig({...args, webviewInstaller});
  assert.equal(config.bundle.windows.webviewInstallMode.type, 'skip');
  assert.equal(config.bundle.resources[webviewInstaller], 'dependencies/MicrosoftEdgeWebView2RuntimeInstallerX64.exe');
  assert.ok(config.bundle.windows.nsis.installerHooks.endsWith('intranet-installer-hooks.nsh'));
});

test('rejects unpinned NumPy before preparing an installer', async t => {
  const args = fixture(t);
  args.put(args.runtime, 'runtime-lock.json', JSON.stringify({dependencies: {numpy: '2.5.5'}}));
  await assert.rejects(intranetConfig(args), /pinned compatible/);
});

test('rejects a missing BGE native runtime before creating a config', async t => {
  const args = fixture(t);
  rmSync(join(args.runtime, 'python/Lib/site-packages/torch/lib/torch_cpu.dll'));
  await assert.rejects(intranetConfig(args), /torch_cpu.dll/);
});

test('rejects corrupt or unlisted OCR files', async t => {
  const args = fixture(t);
  args.put(args.doclingComponent, 'models/ocr.onnx', 'changed');
  await assert.rejects(intranetConfig(args), /integrity check failed/);
  args.put(args.doclingComponent, 'models/ocr.onnx');
  args.put(args.doclingComponent, 'unlisted.py');
  await assert.rejects(intranetConfig(args), /Unlisted/);
});

test('rejects traversal and incompatible platforms', async t => {
  const args = fixture(t);
  const path = join(args.doclingComponent, 'manifest.json');
  const manifest = JSON.parse(readFileSync(path));
  manifest.platform = 'macos-aarch64';
  writeFileSync(path, JSON.stringify(manifest));
  await assert.rejects(intranetConfig(args), /Windows x64/);
  manifest.platform = 'windows-x86_64';
  manifest.files[0].path = '../outside.exe';
  writeFileSync(path, JSON.stringify(manifest));
  await assert.rejects(intranetConfig(args), /manifest entry/);
});

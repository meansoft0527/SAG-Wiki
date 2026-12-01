// Produce a Tauri override only after both offline runtimes have been verified.
import {createHash} from 'node:crypto';
import {createReadStream, existsSync, lstatSync, readFileSync, readdirSync, realpathSync, writeFileSync} from 'node:fs';
import {dirname, isAbsolute, join, relative, resolve, sep} from 'node:path';
import {fileURLToPath} from 'node:url';
import {parseArgs} from 'node:util';

async function digest(path) {
  const hash = createHash('sha256');
  for await (const block of createReadStream(path)) hash.update(block);
  return hash.digest('hex');
}

function regular(root, file) {
  const path = join(root, file);
  if (!existsSync(path) || !lstatSync(path).isFile() || lstatSync(path).isSymbolicLink()) {
    throw new Error(`Missing offline component file: ${file}`);
  }
  return path;
}

export async function intranetConfig({runtime, doclingComponent, componentMode = 'companion', diagnosticExe, webviewInstaller,
  projectRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')}) {
  if (!['companion', 'bundled'].includes(componentMode)) throw new Error('Invalid component mode');
  runtime = realpathSync(runtime);
  doclingComponent = realpathSync(doclingComponent);
  for (const file of ['python/python.exe', 'python/python312.dll', 'python/python312._pth',
    'python/vcruntime140.dll', 'python/vcruntime140_1.dll', 'python/msvcp140.dll',
    'python/Lib/site-packages/torch/lib/torch_cpu.dll',
    'python/Lib/site-packages/torch/lib/libiomp5md.dll',
    'python/Lib/site-packages/transformers/__init__.py',
    'python/Lib/site-packages/numpy-2.3.5.dist-info/METADATA',
    'bge/model.safetensors', 'bge/config.json', 'bge/tokenizer.json', 'bge/tokenizer_config.json']) {
    regular(runtime, file);
  }
  const lock = JSON.parse(readFileSync(regular(runtime, 'runtime-lock.json'), 'utf8'));
  if (lock.platform !== 'windows-x86_64' || lock.dependencies?.numpy !== '2.3.5' ||
      lock.dependencies?.torch !== '2.9.1+cpu' || lock.dependencies?.transformers !== '4.57.6' ||
      lock.numpy_sha256 !== '86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa') {
    throw new Error('Expected the pinned compatible Windows BGE runtime');
  }
  const manifest = JSON.parse(readFileSync(regular(doclingComponent, 'manifest.json'), 'utf8'));
  if (manifest.schema !== 1 || manifest.platform !== 'windows-x86_64' || manifest.profile !== 'documents' ||
      !/^2\.140\.0-documents\.[1-9]\d*$/.test(manifest.component_version) ||
      manifest.python !== 'python/python.exe' || manifest.site_packages !== 'site-packages' || manifest.models !== 'models' ||
      !Array.isArray(manifest.files) || !manifest.files.length) {
    throw new Error('Expected a complete compatible Windows x64 Docling document component');
  }
  const seen = new Set();
  for (const file of manifest.files) {
    const parts = typeof file.path === 'string' ? file.path.split('/') : [];
    if (!parts.length || parts.some(part => !part || part === '..' || part === '.' || part.includes('\\') || part.includes(':')) ||
        isAbsolute(file.path) || file.path === 'manifest.json' || file.path === 'ready' || seen.has(file.path) ||
        !Number.isSafeInteger(file.size) || file.size < 0 || !/^[a-f0-9]{64}$/.test(file.sha256)) {
      throw new Error('Invalid Docling component manifest entry');
    }
    seen.add(file.path);
    const path = regular(doclingComponent, file.path);
    const rel = relative(doclingComponent, realpathSync(path));
    if (rel.startsWith(`..${sep}`) || isAbsolute(rel) || lstatSync(path).size !== file.size || await digest(path) !== file.sha256) {
      throw new Error(`Docling component integrity check failed: ${file.path}`);
    }
  }
  function checkTree(directory) {
    for (const entry of readdirSync(directory, {withFileTypes: true})) {
      const path = join(directory, entry.name);
      const key = relative(doclingComponent, path).split(sep).join('/');
      if (entry.isSymbolicLink() || (!entry.isDirectory() && !entry.isFile())) throw new Error(`Unsupported component entry: ${key}`);
      if (entry.isDirectory()) checkTree(path);
      else if (key !== 'manifest.json' && !seen.has(key)) throw new Error(`Unlisted Docling component file: ${key}`);
    }
  }
  checkTree(doclingComponent);
  for (const file of ['python/python.exe']) {
    if (!seen.has(file)) throw new Error(`Docling manifest is missing ${file}`);
  }
  if (!existsSync(join(doclingComponent, 'site-packages')) || !existsSync(join(doclingComponent, 'models'))) {
    throw new Error('Docling dependencies or recognition models are missing');
  }
  const config = JSON.parse(readFileSync(join(projectRoot, 'src-tauri/tauri.windows.conf.json'), 'utf8'));
  Object.assign(config.bundle.resources, {
    [`${runtime}/python/`]: 'local-model/python/',
    [`${runtime}/bge/`]: 'local-model/bge/',
    [`${runtime}/runtime-lock.json`]: 'local-model/runtime-lock.json',
  });
  if (componentMode === 'bundled') config.bundle.resources[`${doclingComponent}/`] = 'components/docling-documents/';
  if (diagnosticExe) {
    diagnosticExe = realpathSync(diagnosticExe);
    if (readFileSync(diagnosticExe).subarray(0, 2).toString() !== 'MZ') throw new Error('Expected a Windows diagnostic executable');
    config.bundle.resources[diagnosticExe] = 'local-model/sag-bge-diagnostics.exe';
  }
  config.bundle.windows.webviewInstallMode = {type: 'offlineInstaller', silent: true};
  if (webviewInstaller) {
    webviewInstaller = realpathSync(webviewInstaller);
    if (readFileSync(webviewInstaller).subarray(0, 2).toString() !== 'MZ') throw new Error('Expected a Windows WebView2 offline installer');
    config.bundle.resources[webviewInstaller] = 'dependencies/MicrosoftEdgeWebView2RuntimeInstallerX64.exe';
    // The private installer hook checks the registry and runs this local payload.
    // Tauri's default offline mode resolves the latest download URL during build.
    config.bundle.windows.webviewInstallMode = {type: 'skip'};
  }
  config.bundle.windows.nsis.installerHooks = join(projectRoot, 'src-tauri/windows/intranet-installer-hooks.nsh');
  return config;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const {values} = parseArgs({options: {
    runtime: {type: 'string'}, 'docling-component': {type: 'string'}, output: {type: 'string'},
    'component-mode': {type: 'string', default: 'companion'}, 'diagnostic-exe': {type: 'string'},
    'webview-installer': {type: 'string'},
  }});
  if (!values.runtime || !values['docling-component'] || !values.output) {
    throw new Error('Usage: node scripts/prepare-windows-intranet.mjs --runtime DIR --docling-component DIR --output FILE');
  }
  const config = await intranetConfig({runtime: values.runtime, doclingComponent: values['docling-component'],
    componentMode: values['component-mode'], diagnosticExe: values['diagnostic-exe'], webviewInstaller: values['webview-installer']});
  writeFileSync(values.output, JSON.stringify(config, null, 2) + '\n');
  console.log(`Verified offline resources; wrote ${values.output}. Run the BGE diagnostic on Windows before delivery.`);
  if (values['component-mode'] === 'companion') console.log('Ship the verified Docling directory beside Setup.exe as components/docling-documents/; the installer copies it offline.');
}

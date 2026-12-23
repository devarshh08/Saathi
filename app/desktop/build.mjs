// Builds the shareable Saathi desktop package for Windows.
//
//   cd app
//   node desktop/build.mjs                 package without downloadable models (they download once on first run;
//                                          a custom fine-tuned model, config.customModel, is always included)
//   node desktop/build.mjs --with-models   include the models too (bigger, but works fully offline from the start)
//   node desktop/build.mjs --zip           also make release/Saathi-windows.zip
//
// Never included: your therapist-data/ folder, evaluation runs, training data, books in
// knowledge/books (and their passages in the search index), or any settings from this PC.
// The app code ships as one minified bundle (no readable source), and "Install Saathi.cmd"
// copies the package into the Windows user's own folder, which other users of the PC can't open.
import { execFileSync, execSync } from 'node:child_process';
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const APP = path.resolve(here, '..');
const ROOT = path.resolve(APP, '..');
const OUT = path.join(ROOT, 'release', 'Saathi');
const withModels = process.argv.includes('--with-models');
const zip = process.argv.includes('--zip');
const config = JSON.parse(readFileSync(path.join(APP, 'config.json'), 'utf8'));
const log = (...a) => console.log('•', ...a);

if (process.platform !== 'win32') throw new Error('This build script makes the Windows package. Run it on Windows.');

// ---------- icon: the Saathi orb, drawn into a 64x64 .ico ----------
function makeIcon(file) {
  const S = 64;
  const px = Buffer.alloc(S * S * 4);
  const light = [0xb9, 0xd3, 0xc8], mid = [0x6f, 0x9a, 0x8a], dark = [0x4f, 0x7b, 0x6c];
  const mix = (a, b, t) => a.map((v, i) => Math.round(v + (b[i] - v) * t));
  for (let y = 0; y < S; y++) {
    for (let x = 0; x < S; x++) {
      const dx = x + 0.5 - S / 2, dy = y + 0.5 - S / 2;
      const r = Math.hypot(dx, dy) / (S / 2 - 2);
      const g = Math.min(1, Math.hypot(x + 0.5 - S * 0.36, y + 0.5 - S * 0.34) / (S * 0.75));
      const c = g < 0.55 ? mix(light, mid, g / 0.55) : mix(mid, dark, (g - 0.55) / 0.45);
      const alpha = r <= 1 ? 255 : r < 1.06 ? Math.round(255 * (1.06 - r) / 0.06) : 0;
      const row = S - 1 - y; // BMP rows run bottom-up
      const i = (row * S + x) * 4;
      px[i] = c[2]; px[i + 1] = c[1]; px[i + 2] = c[0]; px[i + 3] = alpha;
    }
  }
  const mask = Buffer.alloc(S * (S / 8)); // all zero: alpha channel decides transparency
  const bmp = Buffer.alloc(40);
  bmp.writeUInt32LE(40, 0); bmp.writeInt32LE(S, 4); bmp.writeInt32LE(S * 2, 8);
  bmp.writeUInt16LE(1, 12); bmp.writeUInt16LE(32, 14); bmp.writeUInt32LE(px.length + mask.length, 20);
  const head = Buffer.alloc(22);
  head.writeUInt16LE(0, 0); head.writeUInt16LE(1, 2); head.writeUInt16LE(1, 4);
  head.writeUInt8(S, 6); head.writeUInt8(S, 7); head.writeUInt16LE(1, 10); head.writeUInt16LE(32, 12);
  head.writeUInt32LE(bmp.length + px.length + mask.length, 14); head.writeUInt32LE(22, 18);
  writeFileSync(file, Buffer.concat([head, bmp, px, mask]));
}

const sizeOf = (p) => (statSync(p).isDirectory() ? readdirSync(p).reduce((n, f) => n + sizeOf(path.join(p, f)), 0) : statSync(p).size);

// ---------- start clean ----------
rmSync(OUT, { recursive: true, force: true });
mkdirSync(OUT, { recursive: true });

log('Building the interface');
execSync('node build.mjs', { cwd: APP, stdio: 'inherit' });

log('Copying the interface');
cpSync(path.join(APP, 'dist'), path.join(OUT, 'app', 'dist'), { recursive: true });
mkdirSync(path.join(OUT, 'app', 'desktop'), { recursive: true });
makeIcon(path.join(OUT, 'app', 'desktop', 'saathi.ico'));
writeFileSync(path.join(OUT, 'app', 'config.json'), JSON.stringify(config, null, 2));

// The launcher, the whole server and Express go into one minified file, so the package holds no
// readable source code. It sits where the launcher always lived (app/desktop/launcher.mjs), so the
// paths the code works out from its own location stay the same.
log('Bundling the app code into one minified file');
const esbuild = await import('esbuild');
await esbuild.build({
  entryPoints: [path.join(here, 'launcher.mjs')],
  outfile: path.join(OUT, 'app', 'desktop', 'launcher.mjs'),
  bundle: true,
  platform: 'node',
  format: 'esm',
  target: 'node22',
  minify: true,
  legalComments: 'none',
  // Express is CommonJS and calls require(); give the ES module bundle a real require.
  banner: { js: "import{createRequire as __saathiRequire}from'node:module';const require=__saathiRequire(import.meta.url);" },
  logLevel: 'warning',
});

log('Copying the knowledge base (exercise cards and open manuals only)');
const index = JSON.parse(readFileSync(path.join(ROOT, 'knowledge', 'index', 'index.json'), 'utf8'));
const books = new Set(index.sources.filter((s) => s.kind === 'book').map((s) => s.id));
index.sources = index.sources.filter((s) => s.kind !== 'book');
index.items = index.items.filter((it) => !books.has(it.source));
if (books.size) log(`Left out ${books.size} personal book(s) from the search index`);
mkdirSync(path.join(OUT, 'knowledge', 'index'), { recursive: true });
writeFileSync(path.join(OUT, 'knowledge', 'index', 'index.json'), JSON.stringify(index));

log('Copying the runtimes (signed official builds)');
mkdirSync(path.join(OUT, 'runtime', 'node'), { recursive: true });
cpSync(process.execPath, path.join(OUT, 'runtime', 'node', 'node.exe'));
const nodeLicense = path.join(path.dirname(process.execPath), 'LICENSE');
if (existsSync(nodeLicense)) cpSync(nodeLicense, path.join(OUT, 'runtime', 'node', 'LICENSE'));

const ollamaSrc = path.join(process.env.LOCALAPPDATA, 'Programs', 'Ollama');
if (!existsSync(path.join(ollamaSrc, 'ollama.exe'))) throw new Error('Install Ollama on this PC first; the package copies its runtime.');
const ollamaOut = path.join(OUT, 'runtime', 'ollama');
mkdirSync(path.join(ollamaOut, 'lib', 'ollama'), { recursive: true });
cpSync(path.join(ollamaSrc, 'ollama.exe'), path.join(ollamaOut, 'ollama.exe'));
// Keep: CPU libraries, modern NVIDIA (CUDA 13) and Vulkan (AMD, Intel, older NVIDIA). Skip CUDA 12 and ROCm to save ~2.3 GB.
const SKIP = new Set(['cuda_v12', 'rocm_v7_1', 'rocm']);
for (const entry of readdirSync(path.join(ollamaSrc, 'lib', 'ollama'))) {
  if (SKIP.has(entry) || entry.startsWith('rocm')) continue;
  cpSync(path.join(ollamaSrc, 'lib', 'ollama', entry), path.join(ollamaOut, 'lib', 'ollama', entry), { recursive: true });
}

// Saathi's own fine-tuned model can't be downloaded from Ollama's library, so it is always bundled.
const bundle = withModels ? [config.model, config.embeddingModel] : config.customModel ? [config.model] : [];
if (bundle.length) {
  log(`Copying the models: ${bundle.join(', ')}`);
  const modelsSrc = process.env.OLLAMA_MODELS ?? path.join(ROOT, 'models');
  for (const name of bundle) {
    const [repo, tag = 'latest'] = name.split(':');
    // Downloaded models live under manifests/, models made with `ollama create` (Ollama 0.40+) under manifests-v2/.
    const manifestRel = [
      path.join('manifests', 'registry.ollama.ai', 'library', repo, tag),
      path.join('manifests-v2', 'ollama.com', 'library', repo, tag),
    ].find((rel) => existsSync(path.join(modelsSrc, rel)));
    if (!manifestRel) throw new Error(`Model ${name} isn't installed in ${modelsSrc}.`);
    const manifest = JSON.parse(readFileSync(path.join(modelsSrc, manifestRel), 'utf8'));
    cpSync(path.join(modelsSrc, manifestRel), path.join(OUT, 'models', manifestRel));
    for (const layer of [manifest.config, ...manifest.layers]) {
      const blob = layer.digest.replace(':', '-');
      cpSync(path.join(modelsSrc, 'blobs', blob), path.join(OUT, 'models', 'blobs', blob));
    }
  }
}

log('Writing the launcher and notes');
writeFileSync(
  path.join(OUT, 'Saathi.cmd'),
  '@echo off\r\nrem Opens Saathi. After the first run you can also use the Saathi shortcut on your Desktop or Start menu.\r\nstart "" /min "%~dp0runtime\\node\\node.exe" "%~dp0app\\desktop\\launcher.mjs"\r\n',
);
// Install Saathi.cmd copies the package into this Windows user's own folder (%LOCALAPPDATA%\Programs\Saathi),
// which other standard users of the PC can't open. Uninstall Saathi.cmd removes it again (never the data folder).
const crlf = (s) => s.replace(/\r?\n/g, '\r\n');
writeFileSync(path.join(OUT, 'Install Saathi.cmd'), crlf(readFileSync(path.join(here, 'install.cmd'), 'utf8')));
writeFileSync(path.join(OUT, 'Uninstall Saathi.cmd'), crlf(readFileSync(path.join(here, 'uninstall.cmd'), 'utf8')));
writeFileSync(path.join(OUT, 'How to use Saathi.txt'), crlf(readFileSync(path.join(here, 'HOW-TO-USE.txt'), 'utf8')));
writeFileSync(path.join(OUT, 'THIRD-PARTY-NOTICES.txt'), readFileSync(path.join(here, 'THIRD-PARTY-NOTICES.txt'), 'utf8'));

// ---------- safety check: nothing personal slipped in ----------
const forbidden = ['therapist-data', 'eval', 'training', 'books'];
const walk = (d) => readdirSync(d, { withFileTypes: true }).flatMap((e) => (e.isDirectory() ? [path.join(d, e.name), ...walk(path.join(d, e.name))] : []));
const bad = walk(OUT).filter((d) => forbidden.includes(path.basename(d)) && !d.includes('node_modules'));
if (bad.length) throw new Error(`Personal or private folders ended up in the package: ${bad.join(', ')}`);
// ...and no readable source: the app code must only exist as the one bundled file.
const sources = walk(path.join(OUT, 'app')).filter((d) => ['server', 'node_modules', 'src', 'web'].includes(path.basename(d)));
if (sources.length) throw new Error(`Source folders ended up in the package: ${sources.join(', ')}`);

log(`Package ready: ${OUT} (${(sizeOf(OUT) / 1e9).toFixed(2)} GB)`);

if (zip) {
  const zipFile = path.join(ROOT, 'release', 'Saathi-windows.zip');
  rmSync(zipFile, { force: true });
  log('Zipping (this takes a few minutes)');
  // Windows' own tar (bsdtar) writes zip files. A GNU tar earlier in PATH (e.g. from Git) can't, and misreads "D:" as a host.
  const tar = path.join(process.env.SystemRoot ?? 'C:\\Windows', 'System32', 'tar.exe');
  execFileSync(tar, ['-a', '-c', '-f', zipFile, '-C', path.dirname(OUT), 'Saathi'], { stdio: 'inherit' });
  log(`Zip ready: ${zipFile} (${(statSync(zipFile).size / 1e9).toFixed(2)} GB)`);
}

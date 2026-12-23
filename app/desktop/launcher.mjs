// Saathi desktop launcher.
//
// Runs with the bundled (signed) Node.js. It:
//   1. starts the bundled Ollama on a private port, with models kept in this device's app folder,
//   2. starts the Saathi server in desktop mode,
//   3. opens Saathi in its own window (Edge or Chrome "app" mode: no tabs or address bar),
//   4. creates Desktop and Start menu shortcuts the first time.
// When the window has been closed for a while, the server stops and so does Ollama.
//
// Layout of the package:
//   Saathi/app/...            server, interface, this launcher
//   Saathi/runtime/node/      node.exe (official build, signed by the OpenJS Foundation)
//   Saathi/runtime/ollama/    ollama.exe + libraries (official build, signed by Ollama Inc.)
//   Saathi/knowledge/index/   exercise cards and manual passages
//   Saathi/models/            optional: models included in the package (otherwise downloaded once)
import { spawn, execFile } from 'node:child_process';
import { existsSync, mkdirSync, openSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(here, '..', '..');
const PORT = Number(process.env.SAATHI_PORT) || 5327;
const OLLAMA_PORT = Number(process.env.SAATHI_OLLAMA_PORT) || 11535;
const URL_ = `http://127.0.0.1:${PORT}`;
const isWin = process.platform === 'win32';

function appHome() {
  if (process.env.SAATHI_HOME) return path.resolve(process.env.SAATHI_HOME);
  if (isWin) return path.join(process.env.LOCALAPPDATA ?? os.homedir(), 'Saathi');
  if (process.platform === 'darwin') return path.join(os.homedir(), 'Library', 'Application Support', 'Saathi');
  return path.join(process.env.XDG_CONFIG_HOME ?? path.join(os.homedir(), '.config'), 'saathi');
}
const HOME = appHome();
mkdirSync(path.join(HOME, 'logs'), { recursive: true });

async function responds(url) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(1500) });
    return r.ok;
  } catch {
    return false;
  }
}

async function waitFor(url, seconds) {
  for (let i = 0; i < seconds * 2; i++) {
    if (await responds(url)) return true;
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

function openWindow() {
  if (process.env.SAATHI_NO_WINDOW === '1') return; // automated tests
  const app = [`--app=${URL_}`, `--user-data-dir=${path.join(HOME, 'window')}`, '--no-first-run', '--no-default-browser-check', '--window-size=1180,820'];
  const candidates = isWin
    ? [
        path.join(process.env['ProgramFiles(x86)'] ?? '', 'Microsoft/Edge/Application/msedge.exe'),
        path.join(process.env.ProgramFiles ?? '', 'Microsoft/Edge/Application/msedge.exe'),
        path.join(process.env.ProgramFiles ?? '', 'Google/Chrome/Application/chrome.exe'),
        path.join(process.env.LOCALAPPDATA ?? '', 'Google/Chrome/Application/chrome.exe'),
      ]
    : process.platform === 'darwin'
      ? ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge']
      : ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/microsoft-edge'];
  const browser = candidates.find((p) => p && existsSync(p));
  if (browser) {
    spawn(browser, app, { detached: true, stdio: 'ignore' }).unref();
  } else if (isWin) {
    spawn('cmd', ['/c', 'start', '', URL_], { detached: true, stdio: 'ignore', windowsHide: true }).unref();
  } else {
    spawn(process.platform === 'darwin' ? 'open' : 'xdg-open', [URL_], { detached: true, stdio: 'ignore' }).unref();
  }
}

function createShortcuts() {
  const marker = path.join(HOME, 'shortcuts-created');
  if (!isWin || process.env.SAATHI_NO_SHORTCUTS === '1' || existsSync(marker)) return;
  const node = process.execPath;
  const icon = path.join(here, 'saathi.ico');
  const ps = `$s = New-Object -ComObject WScript.Shell;
    foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
      $l = $s.CreateShortcut((Join-Path $dir 'Saathi.lnk'));
      $l.TargetPath = '${node.replace(/'/g, "''")}';
      $l.Arguments = '"${fileURLToPath(import.meta.url).replace(/'/g, "''")}"';
      $l.WorkingDirectory = '${ROOT.replace(/'/g, "''")}';
      $l.IconLocation = '${icon.replace(/'/g, "''")}';
      $l.WindowStyle = 7;
      $l.Description = 'Saathi, a private counselling companion';
      $l.Save() }`;
  execFile('powershell.exe', ['-NoProfile', '-Command', ps], { windowsHide: true }, (err) => {
    if (!err) writeFileSync(marker, new Date().toISOString());
  });
}

async function main() {
  // Already running? Just bring up another window.
  if (await responds(`${URL_}/api/status`)) {
    openWindow();
    return;
  }

  // Re-launch hidden, so no console window stays open while Saathi runs.
  if (isWin && !process.argv.includes('--child')) {
    const log = openSync(path.join(HOME, 'logs', 'saathi.log'), 'a');
    spawn(process.execPath, [fileURLToPath(import.meta.url), '--child'], {
      detached: true,
      windowsHide: true,
      stdio: ['ignore', log, log],
      cwd: ROOT,
    }).unref();
    return;
  }

  console.log(`\n--- Saathi starting ${new Date().toISOString()} ---`);

  // Models: the package's own models/ folder if it was built with models, else this device's app folder.
  const bundledModels = path.join(ROOT, 'models');
  const hasBundled = ['manifests', 'manifests-v2'].some((d) => existsSync(path.join(bundledModels, d)));
  const modelsDir = process.env.SAATHI_MODELS_DIR ?? (hasBundled ? bundledModels : path.join(HOME, 'models'));
  mkdirSync(modelsDir, { recursive: true });

  let ollama = null;
  let ollamaUrl = `http://127.0.0.1:${OLLAMA_PORT}`;
  const bundledOllama = path.join(ROOT, 'runtime', 'ollama', isWin ? 'ollama.exe' : 'ollama');
  if (existsSync(bundledOllama)) {
    if (!(await responds(`${ollamaUrl}/api/version`))) {
      ollama = spawn(bundledOllama, ['serve'], {
        env: {
          ...process.env,
          OLLAMA_HOST: `127.0.0.1:${OLLAMA_PORT}`,
          OLLAMA_MODELS: modelsDir,
          OLLAMA_NO_CLOUD: '1',
          OLLAMA_KEEP_ALIVE: '30m',
        },
        windowsHide: true,
        stdio: ['ignore', 'inherit', 'inherit'],
      });
      const kill = () => ollama && !ollama.killed && ollama.kill();
      process.on('exit', kill);
      process.on('SIGINT', () => process.exit(0));
      process.on('SIGTERM', () => process.exit(0));
    }
    if (!(await waitFor(`${ollamaUrl}/api/version`, 90))) console.error('Ollama did not start.');
  } else {
    // Development checkout without a bundled runtime: use an Ollama that's already installed.
    ollamaUrl = 'http://127.0.0.1:11434';
  }

  process.env.SAATHI_DESKTOP = '1';
  process.env.SAATHI_HOME = HOME;
  process.env.PORT = String(PORT);
  process.env.OLLAMA_URL = ollamaUrl;
  await import('../server/index.js');

  if (await waitFor(`${URL_}/api/status`, 30)) openWindow();
  createShortcuts();
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});

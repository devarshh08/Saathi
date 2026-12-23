// Portable data folders.
//
// Everything about the person lives in one folder (profile, sessions, notes, homework, mood).
// It holds no absolute paths and nothing device-specific, so it can be copied to another
// computer (USB stick, cloud drive) and opened there: the conversation history resumes.
//
// saathi.json in the folder marks it as Saathi data and records which device last had it open,
// so opening it on a second device while the first is still using it gives a warning.
//
// Which folder to use is a per-device setting, stored outside the data folder:
//   desktop app: %LOCALAPPDATA%\Saathi\settings.json (or ~/Library/Application Support/Saathi, ~/.config/saathi)
//   development: none; the project's therapist-data/ folder is used.
import { execFile } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync, accessSync, constants } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import * as cf from './casefile.js';

export const MANIFEST = 'saathi.json';
export const FORMAT_VERSION = 1;
const HEARTBEAT_MS = 60_000;
const IN_USE_MS = 3 * 60_000; // another device's heartbeat newer than this = folder probably open there

export const DESKTOP = process.env.SAATHI_DESKTOP === '1';

export function appHome() {
  if (process.env.SAATHI_HOME) return path.resolve(process.env.SAATHI_HOME);
  if (process.platform === 'win32') return path.join(process.env.LOCALAPPDATA ?? os.homedir(), 'Saathi');
  if (process.platform === 'darwin') return path.join(os.homedir(), 'Library', 'Application Support', 'Saathi');
  return path.join(process.env.XDG_CONFIG_HOME ?? path.join(os.homedir(), '.config'), 'saathi');
}

const settingsFile = () => path.join(appHome(), 'settings.json');

export function readSettings() {
  try {
    return JSON.parse(readFileSync(settingsFile(), 'utf8'));
  } catch {
    return {};
  }
}

export function writeSettings(patch) {
  const next = { ...readSettings(), ...patch };
  mkdirSync(appHome(), { recursive: true });
  writeFileSync(settingsFile(), JSON.stringify(next, null, 2));
  return next;
}

export const deviceName = () => os.hostname();

function readManifest(dir) {
  try {
    return JSON.parse(readFileSync(path.join(dir, MANIFEST), 'utf8'));
  } catch {
    return null;
  }
}

/** Describes a folder so the setup screen can say what will happen if it's used. */
export function inspectFolder(dir) {
  const full = path.resolve(dir);
  if (!existsSync(full)) return { path: full, exists: false };
  if (!statSync(full).isDirectory()) return { path: full, exists: true, isFile: true };
  let writable = true;
  try {
    accessSync(full, constants.W_OK);
  } catch {
    writable = false;
  }
  const entries = readdirSync(full).filter((n) => !n.startsWith('.'));
  const manifest = readManifest(full);
  // Folders made before saathi.json existed still count if they have the case-file layout.
  const looksLikeSaathi = Boolean(manifest) || (entries.includes('profile.md') && entries.includes('sessions'));
  let sessions = 0;
  if (looksLikeSaathi && existsSync(path.join(full, 'sessions'))) {
    sessions = readdirSync(path.join(full, 'sessions')).filter((f) => f.endsWith('.md')).length;
  }
  const other = manifest?.lastOpenedBy;
  const inUseElsewhere =
    Boolean(other) && other.device !== deviceName() && Date.now() - Date.parse(other.at) < IN_USE_MS;
  return {
    path: full,
    exists: true,
    writable,
    empty: entries.length === 0,
    isSaathi: looksLikeSaathi,
    newerFormat: manifest ? manifest.formatVersion > FORMAT_VERSION : false,
    sessions,
    lastOpenedBy: other ?? null,
    inUseElsewhere,
  };
}

function writeManifest(dir) {
  const existing = readManifest(dir) ?? { app: 'Saathi', formatVersion: FORMAT_VERSION, createdAt: new Date().toISOString() };
  existing.lastOpenedBy = { device: deviceName(), at: new Date().toISOString() };
  writeFileSync(path.join(dir, MANIFEST), JSON.stringify(existing, null, 2));
}

let heartbeat = null;

/** Switches the app to a data folder, creating the case-file layout if needed. */
export function useFolder(dir) {
  const full = path.resolve(dir);
  mkdirSync(full, { recursive: true });
  cf.setDataDir(full);
  cf.ensureCaseFile();
  writeManifest(full);
  clearInterval(heartbeat);
  heartbeat = setInterval(() => {
    try {
      writeManifest(full);
    } catch {
      // Folder unplugged or offline cloud drive: carry on; the next write will report it.
    }
  }, HEARTBEAT_MS);
  heartbeat.unref();
  return full;
}

/**
 * Picks the folder to use at start-up. Returns null when the desktop app has no folder yet
 * (or the saved one is missing, e.g. a USB drive that isn't plugged in): the app then shows setup.
 */
export function startupFolder(defaultDir) {
  if (!DESKTOP) return defaultDir;
  const { dataDir } = readSettings();
  if (dataDir && existsSync(dataDir) && inspectFolder(dataDir).isSaathi) return dataDir;
  return null;
}

/** Opens the system's folder picker. Resolves to a path, or null if cancelled or unavailable. */
export function pickFolder(title = 'Choose a folder for your Saathi data') {
  return new Promise((resolve) => {
    if (process.platform === 'win32') {
      const ps = `Add-Type -AssemblyName System.Windows.Forms;
        $f = New-Object System.Windows.Forms.FolderBrowserDialog;
        $f.Description = '${title.replace(/'/g, "''")}';
        $f.UseDescriptionForTitle = $true;
        $f.ShowNewFolderButton = $true;
        $owner = New-Object System.Windows.Forms.Form -Property @{TopMost = $true};
        if ($f.ShowDialog($owner) -eq 'OK') { [Console]::Out.Write($f.SelectedPath) }`;
      execFile('powershell.exe', ['-NoProfile', '-STA', '-Command', ps], { windowsHide: true }, (err, out) =>
        resolve(err ? null : out.trim() || null),
      );
    } else if (process.platform === 'darwin') {
      execFile('osascript', ['-e', `POSIX path of (choose folder with prompt "${title}")`], (err, out) =>
        resolve(err ? null : out.trim() || null),
      );
    } else {
      execFile('zenity', ['--file-selection', '--directory', `--title=${title}`], (err, out) =>
        resolve(err ? null : out.trim() || null),
      );
    }
  });
}

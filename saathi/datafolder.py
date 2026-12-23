"""Portable data folders.

Everything about the person lives in one folder (profile, sessions, notes, homework, mood).
It holds no absolute paths and nothing device-specific, so it can be copied to another
computer (USB stick, cloud drive) and opened there: the conversation history resumes.

saathi.json in the folder marks it as Saathi data and records which device last had it open,
so opening it on a second device while the first is still using it gives a warning.

Which folder to use is a per-device setting, stored outside the data folder:
  desktop app: %LOCALAPPDATA%\\Saathi\\settings.json (or ~/Library/Application Support/Saathi, ~/.config/saathi)
  development: none; the project's therapist-data/ folder is used.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import casefile as cf

MANIFEST = 'saathi.json'
FORMAT_VERSION = 1
HEARTBEAT_S = 60
IN_USE_S = 3 * 60  # another device's heartbeat newer than this = folder probably open there

DESKTOP: bool = os.environ.get('SAATHI_DESKTOP') == '1'


def app_home() -> Path:
    """This device's Saathi folder (settings, logs, the app window's profile, downloaded models)."""
    if os.environ.get('SAATHI_HOME'):
        return Path(os.path.abspath(os.environ['SAATHI_HOME']))
    if sys.platform == 'win32':
        return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Saathi'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'Saathi'
    return Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'saathi'


def _settings_file() -> Path:
    return app_home() / 'settings.json'


def _dumps(value: Any) -> str:
    """JSON.stringify(value, null, 2)."""
    return json.dumps(value, indent=2, ensure_ascii=False)


def read_settings() -> dict[str, Any]:
    try:
        value = json.loads(_settings_file().read_text(encoding='utf-8'))
    except Exception:
        return {}
    return value if isinstance(value, dict) else {}


def write_settings(patch: dict[str, Any]) -> dict[str, Any]:
    nxt = {**read_settings(), **patch}
    app_home().mkdir(parents=True, exist_ok=True)
    with open(_settings_file(), 'w', encoding='utf-8', newline='\n') as f:
        f.write(_dumps(nxt))
    return nxt


def device_name() -> str:
    return socket.gethostname()


def _iso_now() -> str:
    return cf.iso_utc(datetime.now(timezone.utc))


def _read_manifest(dir: Path) -> Any:
    try:
        return json.loads((dir / MANIFEST).read_text(encoding='utf-8'))
    except Exception:
        return None


def _truthy(v: Any) -> bool:
    """JavaScript truthiness of a JSON value ({} and [] are truthy)."""
    if v is None or v is False:
        return False
    if isinstance(v, (int, float)):
        return v != 0 and not (isinstance(v, float) and math.isnan(v))
    if isinstance(v, str):
        return v != ''
    return True


def _number(v: Any) -> float:
    """Number(v) for a JSON value, for the format-version comparison."""
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = cf.js_trim(v)
        if s == '':
            return 0.0
        try:
            return float(int(s, 16)) if s.lower().startswith('0x') else float(s)
        except ValueError:
            return math.nan
    if v is None:
        return 0.0
    return math.nan


def _parse_date_ms(v: Any) -> float:
    """Date.parse(v) in milliseconds, NaN if it isn't an ISO date."""
    if not isinstance(v, str):
        return math.nan
    try:
        d = datetime.fromisoformat(v)
    except ValueError:
        return math.nan
    if d.tzinfo is None:
        # ISO date-times without an offset are local time; date-only forms are UTC.
        d = d.replace(tzinfo=timezone.utc) if 'T' not in v and ' ' not in v else d.astimezone()
    return d.timestamp() * 1000


def inspect_folder(dir: str | os.PathLike[str]) -> dict[str, Any]:
    """Describes a folder so the setup screen can say what will happen if it's used."""
    full = os.path.abspath(dir)
    p = Path(full)
    if not p.exists():
        return {'path': full, 'exists': False}
    if not p.is_dir():
        return {'path': full, 'exists': True, 'isFile': True}
    writable = os.access(full, os.W_OK)
    entries = [n for n in os.listdir(full) if not n.startswith('.')]
    manifest = _read_manifest(p)
    # Folders made before saathi.json existed still count if they have the case-file layout.
    looks_like_saathi = _truthy(manifest) or ('profile.md' in entries and 'sessions' in entries)
    sessions = 0
    if looks_like_saathi and (p / 'sessions').exists():
        sessions = sum(1 for f in os.listdir(p / 'sessions') if f.endswith('.md'))
    other = manifest.get('lastOpenedBy') if isinstance(manifest, dict) else None
    in_use_elsewhere = False
    if _truthy(other):
        device = other.get('device') if isinstance(other, dict) else None
        at = other.get('at') if isinstance(other, dict) else None
        in_use_elsewhere = device != device_name() and time.time() * 1000 - _parse_date_ms(at) < IN_USE_S * 1000
    newer = False
    if _truthy(manifest) and isinstance(manifest, dict) and 'formatVersion' in manifest:
        newer = _number(manifest['formatVersion']) > FORMAT_VERSION
    return {
        'path': full,
        'exists': True,
        'writable': writable,
        'empty': len(entries) == 0,
        'isSaathi': looks_like_saathi,
        'newerFormat': newer,
        'sessions': sessions,
        'lastOpenedBy': other,
        'inUseElsewhere': in_use_elsewhere,
    }


def _write_manifest(dir: Path) -> None:
    existing = _read_manifest(dir)
    if existing is None:
        existing = {'app': 'Saathi', 'formatVersion': FORMAT_VERSION, 'createdAt': _iso_now()}
    if isinstance(existing, dict):
        existing['lastOpenedBy'] = {'device': device_name(), 'at': _iso_now()}
    elif not isinstance(existing, list):
        raise TypeError(f"Cannot create property 'lastOpenedBy' on {type(existing).__name__}")
    with open(dir / MANIFEST, 'w', encoding='utf-8', newline='\n') as f:
        f.write(_dumps(existing))


class _Heartbeat:
    """Rewrites saathi.json every minute while a folder is in use (setInterval + unref in the JS)."""

    def __init__(self, dir: Path) -> None:
        self.dir = dir
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._run, name='saathi-heartbeat', daemon=True)
        self.thread.start()

    def _run(self) -> None:
        while not self.stopped.wait(HEARTBEAT_S):
            try:
                _write_manifest(self.dir)
            except Exception:
                # Folder unplugged or offline cloud drive: carry on; the next write will report it.
                pass

    def stop(self) -> None:
        self.stopped.set()


_heartbeat: _Heartbeat | None = None


def use_folder(dir: str | os.PathLike[str]) -> Path:
    """Switches the app to a data folder, creating the case-file layout if needed."""
    global _heartbeat
    full = Path(os.path.abspath(dir))
    full.mkdir(parents=True, exist_ok=True)
    cf.set_data_dir(full)
    cf.ensure_case_file()
    _write_manifest(full)
    if _heartbeat:
        _heartbeat.stop()
    _heartbeat = _Heartbeat(full)
    return full


def startup_folder(default_dir: str | os.PathLike[str]) -> str | os.PathLike[str] | None:
    """Picks the folder to use at start-up.

    Returns None when the desktop app has no folder yet (or the saved one is missing,
    e.g. a USB drive that isn't plugged in): the app then shows setup.
    """
    if not DESKTOP:
        return default_dir
    data_dir = read_settings().get('dataDir')
    if isinstance(data_dir, str) and data_dir and os.path.exists(data_dir) and inspect_folder(data_dir)['isSaathi']:
        return data_dir
    return None


async def _run_picker(*args: str) -> str | None:
    """Runs a folder-picker command; its trimmed output, or None if it failed or printed nothing."""
    kwargs: dict[str, Any] = {}
    if sys.platform == 'win32':
        kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs
        )
        out, _ = await proc.communicate()
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    return cf.js_trim(out.decode('utf-8', errors='replace')) or None


async def pick_folder(title: str = 'Choose a folder for your Saathi data') -> str | None:
    """Opens the system's folder picker. A path, or None if cancelled or unavailable."""
    if sys.platform == 'win32':
        quoted = title.replace("'", "''")
        ps = f"""Add-Type -AssemblyName System.Windows.Forms;
        $f = New-Object System.Windows.Forms.FolderBrowserDialog;
        $f.Description = '{quoted}';
        $f.UseDescriptionForTitle = $true;
        $f.ShowNewFolderButton = $true;
        $owner = New-Object System.Windows.Forms.Form -Property @{{TopMost = $true}};
        if ($f.ShowDialog($owner) -eq 'OK') {{ [Console]::Out.Write($f.SelectedPath) }}"""
        return await _run_picker('powershell.exe', '-NoProfile', '-STA', '-Command', ps)
    if sys.platform == 'darwin':
        return await _run_picker('osascript', '-e', f'POSIX path of (choose folder with prompt "{title}")')
    return await _run_picker('zenity', '--file-selection', '--directory', f'--title={title}')

"""Saathi desktop launcher.

Runs as ``pythonw.exe -m saathi.launcher`` with the package's own (signed, embeddable)
Python, so no console window opens. It:
  1. starts the bundled Ollama on a private port, with models kept in this device's app folder,
  2. starts the Saathi server in desktop mode,
  3. opens Saathi in its own window (Edge or Chrome "app" mode: no tabs or address bar),
  4. creates Desktop and Start menu shortcuts the first time.
When the window has been closed for a while, the server stops and so does Ollama.

Layout of the package:
  Saathi/saathi/            the Python package (server, this launcher)
  Saathi/web/dist/          the built interface
  Saathi/config.json        settings; Saathi/app/saathi.ico is the shortcut icon
  Saathi/runtime/python/    pythonw.exe (official embeddable build, signed by the Python Software Foundation)
  Saathi/runtime/ollama/    ollama.exe + libraries (official build, signed by Ollama Inc.)
  Saathi/knowledge/index/   exercise cards and manual passages
  Saathi/models/            optional: models included in the package (otherwise downloaded once)
"""

from __future__ import annotations

import atexit
import os
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any

import httpx


def _env_number(name: str, default: int) -> int:
    """Number(process.env[name]) || default."""
    try:
        n = float((os.environ.get(name) or '').strip() or '0')
    except ValueError:
        return default
    return int(n) if n else default


ROOT = Path(os.environ['SAATHI_ROOT']).resolve() if os.environ.get('SAATHI_ROOT') else Path(sys.executable).resolve().parents[2]
PORT = _env_number('SAATHI_PORT', 5327)
OLLAMA_PORT = _env_number('SAATHI_OLLAMA_PORT', 11535)
URL = f'http://127.0.0.1:{PORT}'
IS_WIN = sys.platform == 'win32'
NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WIN else 0


def app_home() -> Path:
    if os.environ.get('SAATHI_HOME'):
        return Path(os.path.abspath(os.environ['SAATHI_HOME']))
    if IS_WIN:
        return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Saathi'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'Saathi'
    return Path(os.environ.get('XDG_CONFIG_HOME', str(Path.home() / '.config'))) / 'saathi'


HOME = app_home()
(HOME / 'logs').mkdir(parents=True, exist_ok=True)


def responds(url: str) -> bool:
    # trust_env=False: ignore HTTP_PROXY and the Windows system proxy, like Node's fetch.
    # Otherwise a PC with a proxy set would route these 127.0.0.1 checks through it.
    try:
        return httpx.get(url, timeout=1.5, trust_env=False).is_success
    except Exception:
        return False


def wait_for(url: str, seconds: int) -> bool:
    for _ in range(seconds * 2):
        if responds(url):
            return True
        time.sleep(0.5)
    return False


def _detached(args: list[str], **kwargs: Any) -> None:
    """Starts a program that outlives this one, with no console window."""
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if IS_WIN else 0
    subprocess.Popen(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=kwargs.pop('creationflags', flags),
        start_new_session=not IS_WIN,
        **kwargs,
    )


def open_window() -> None:
    if os.environ.get('SAATHI_NO_WINDOW') == '1':
        return  # automated tests
    app = [
        f'--app={URL}',
        f"--user-data-dir={HOME / 'window'}",
        '--no-first-run',
        '--no-default-browser-check',
        '--window-size=1180,820',
    ]
    if IS_WIN:
        candidates = [
            os.path.join(os.environ.get('ProgramFiles(x86)', ''), 'Microsoft/Edge/Application/msedge.exe'),
            os.path.join(os.environ.get('ProgramFiles', ''), 'Microsoft/Edge/Application/msedge.exe'),
            os.path.join(os.environ.get('ProgramFiles', ''), 'Google/Chrome/Application/chrome.exe'),
            os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Google/Chrome/Application/chrome.exe'),
        ]
    elif sys.platform == 'darwin':
        candidates = [
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
        ]
    else:
        candidates = ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/microsoft-edge']
    browser = next((p for p in candidates if p and os.path.exists(p)), None)
    if browser:
        _detached([browser, *app])
    elif IS_WIN:
        _detached(['cmd', '/c', 'start', '', URL], creationflags=NO_WINDOW)
    else:
        _detached(['open' if sys.platform == 'darwin' else 'xdg-open', URL])


def _pythonw() -> str:
    """The windowless interpreter next to the one running now."""
    exe = Path(sys.executable)
    w = exe.with_name('pythonw.exe')
    return str(w if w.exists() else exe)


def create_shortcuts() -> None:
    marker = HOME / 'shortcuts-created'
    if not IS_WIN or os.environ.get('SAATHI_NO_SHORTCUTS') == '1' or marker.exists():
        return
    icon = ROOT / 'app' / 'saathi.ico'

    def q(s: Any) -> str:
        return str(s).replace("'", "''")

    ps = f"""$s = New-Object -ComObject WScript.Shell;
    foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {{
      $l = $s.CreateShortcut((Join-Path $dir 'Saathi.lnk'));
      $l.TargetPath = '{q(_pythonw())}';
      $l.Arguments = '-m saathi.launcher';
      $l.WorkingDirectory = '{q(ROOT)}';
      $l.IconLocation = '{q(icon)}';
      $l.WindowStyle = 7;
      $l.Description = 'Saathi, a private counselling companion';
      $l.Save() }}"""
    try:
        r = subprocess.run(
            ['powershell.exe', '-NoProfile', '-Command', ps],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            creationflags=NO_WINDOW,
        )
    except OSError:
        return
    if r.returncode == 0:
        marker.write_text(datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'), encoding='utf-8')


def _log_to_file() -> IO[str]:
    """Sends print() output and errors to HOME/logs/saathi.log (pythonw has no console)."""
    log = open(HOME / 'logs' / 'saathi.log', 'a', encoding='utf-8', buffering=1)
    sys.stdout = log
    sys.stderr = log
    return log


def stop_process_tree(proc: subprocess.Popen[Any] | None) -> None:
    """Stops a process and the runners it started."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if IS_WIN:
            subprocess.run(
                ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                creationflags=NO_WINDOW,
            )
        else:
            proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _after_start() -> None:
    if wait_for(f'{URL}/api/status', 30):
        open_window()
    create_shortcuts()


def main() -> None:
    # Already running? Just bring up another window. (/api/setup answers at once;
    # /api/status can wait up to 3 s for Ollama and make this check miss.)
    if responds(f'{URL}/api/setup'):
        open_window()
        return

    log = _log_to_file() if IS_WIN else None
    print(f"\n--- Saathi starting {datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')} ---")

    # Models: the package's own models/ folder if it was built with models, else this device's app folder.
    bundled_models = ROOT / 'models'
    has_bundled = any((bundled_models / d).exists() for d in ('manifests', 'manifests-v2'))
    models_dir = Path(os.environ['SAATHI_MODELS_DIR']) if 'SAATHI_MODELS_DIR' in os.environ else (bundled_models if has_bundled else HOME / 'models')
    models_dir.mkdir(parents=True, exist_ok=True)

    ollama: subprocess.Popen[Any] | None = None
    ollama_url = f'http://127.0.0.1:{OLLAMA_PORT}'
    bundled_ollama = ROOT / 'runtime' / 'ollama' / ('ollama.exe' if IS_WIN else 'ollama')
    if bundled_ollama.exists():
        if not responds(f'{ollama_url}/api/version'):
            ollama = subprocess.Popen(
                [str(bundled_ollama), 'serve'],
                env={
                    **os.environ,
                    'OLLAMA_HOST': f'127.0.0.1:{OLLAMA_PORT}',
                    'OLLAMA_MODELS': str(models_dir),
                    'OLLAMA_NO_CLOUD': '1',
                    'OLLAMA_KEEP_ALIVE': '30m',
                },
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                creationflags=NO_WINDOW,
            )
            atexit.register(stop_process_tree, ollama)
        if not wait_for(f'{ollama_url}/api/version', 90):
            print('Ollama did not start.', file=sys.stderr)
    else:
        # Development checkout without a bundled runtime: use an Ollama that's already installed.
        ollama_url = 'http://127.0.0.1:11434'

    os.environ['SAATHI_ROOT'] = str(ROOT)
    os.environ['SAATHI_DESKTOP'] = '1'
    os.environ['SAATHI_HOME'] = str(HOME)
    os.environ['PORT'] = str(PORT)
    os.environ['OLLAMA_URL'] = ollama_url

    # Imported only now, so the server reads the settings above.
    from . import server

    threading.Thread(target=_after_start, name='saathi-window', daemon=True).start()
    try:
        server.run()
    finally:
        stop_process_tree(ollama)


if __name__ == '__main__':
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        sys.exit(1)

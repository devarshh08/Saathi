"""Builds the shareable Saathi desktop package for Windows.

    python desktop/build.py                 package without downloadable models (they download once on
                                            first run; a custom fine-tuned model, config customModel, is
                                            always included)
    python desktop/build.py --with-models   include the models too (bigger, but works fully offline from
                                            the start)
    python desktop/build.py --zip           also make release/Saathi-windows.zip
    python desktop/build.py --dry-run       only check that everything the build needs is there

Run it with the Python that should ship (the project's .venv is fine): the package gets the official
embeddable Python of the same version, so the compiled app code matches it.

Never included: your therapist-data/ folder, evaluation runs, training data, books in knowledge/books
(and their passages in the search index), or any settings from this PC. The app code ships as compiled
.pyc files only (no readable source), and "Install Saathi.cmd" copies the package into the Windows
user's own folder, which other users of the PC can't open.

Package layout:
    Saathi/runtime/python/    the official embeddable Python (signed by the Python Software Foundation)
    Saathi/runtime/ollama/    ollama.exe + libraries (official build, signed by Ollama Inc.)
    Saathi/app/lib/           the saathi package and its libraries, compiled (.pyc only, plus NumPy's
                              own compiled extensions, .pyd/.dll, from its official wheel)
    Saathi/app/saathi.ico     the shortcut icon
    Saathi/web/dist/          the interface
    Saathi/config.json
    Saathi/knowledge/index/   exercise cards and manual passages
    Saathi/models/            optional: models included in the package (otherwise downloaded once)
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT / 'release' / 'Saathi'
WEB = ROOT / 'web'
CACHE = ROOT / '.cache'

# The parts of the saathi package the desktop app needs. The knowledge-base builder (saathi.kb) and
# the evaluation (saathi.evaluation) are development tools and stay out.
APP_MODULES = [
    '__init__', 'errors', 'config', 'prompts', 'safety', 'ollama', 'embed', 'knowledge',
    'casefile', 'datafolder', 'sessions', 'server', '__main__', 'launcher',
]
# Subpackages of saathi the app needs at runtime (retrieval); every other subpackage stays out.
APP_SUBPACKAGES = ['rag']
# Libraries the server needs at runtime (pypdf is only for building the knowledge base).
RUNTIME_LIBS = ['starlette', 'uvicorn', 'httpx', 'numpy']
# The only top-level folders of app/lib allowed to hold compiled code (.pyd/.dll): NumPy and the
# libraries its wheel bundles (OpenBLAS, the C++ runtime). Everything else ships as .pyc only.
NATIVE_LIB_DIRS = {'numpy', 'numpy.libs'}
NATIVE_SUFFIXES = {'.pyd', '.dll', '.so'}
# In a .dist-info folder only these are kept: the licences and the package metadata.
DIST_INFO_KEEP = {'METADATA', 'WHEEL', 'top_level.txt', 'entry_points.txt'}


def log(*parts: object) -> None:
    print('\u2022', *parts, flush=True)


def js_round(x: float) -> int:
    """Math.round from JavaScript: halves round up (Python's round() rounds halves to even)."""
    return math.floor(x + 0.5)


# ---------- icon: the Saathi orb, drawn into a 64x64 .ico ----------
def make_icon(file: Path) -> None:
    S = 64
    px = bytearray(S * S * 4)
    light, mid, dark = (0xB9, 0xD3, 0xC8), (0x6F, 0x9A, 0x8A), (0x4F, 0x7B, 0x6C)

    def mix(a: tuple[int, ...], b: tuple[int, ...], t: float) -> list[int]:
        return [js_round(v + (b[i] - v) * t) for i, v in enumerate(a)]

    for y in range(S):
        for x in range(S):
            dx, dy = x + 0.5 - S / 2, y + 0.5 - S / 2
            r = math.hypot(dx, dy) / (S / 2 - 2)
            g = min(1, math.hypot(x + 0.5 - S * 0.36, y + 0.5 - S * 0.34) / (S * 0.75))
            c = mix(light, mid, g / 0.55) if g < 0.55 else mix(mid, dark, (g - 0.55) / 0.45)
            alpha = 255 if r <= 1 else js_round(255 * (1.06 - r) / 0.06) if r < 1.06 else 0
            row = S - 1 - y  # BMP rows run bottom-up
            i = (row * S + x) * 4
            px[i], px[i + 1], px[i + 2], px[i + 3] = c[2], c[1], c[0], alpha
    mask = bytes(S * (S // 8))  # all zero: alpha channel decides transparency
    # BITMAPINFOHEADER: size, width, height (doubled: image + mask), planes, bit count, ..., image size.
    bmp = struct.pack('<IiiHHIIiiII', 40, S, S * 2, 1, 32, 0, len(px) + len(mask), 0, 0, 0, 0)
    # ICONDIR (reserved, type 1 = icon, 1 image) + ICONDIRENTRY.
    head = struct.pack('<HHHBBBBHHII', 0, 1, 1, S, S, 0, 0, 1, 32, len(bmp) + len(px) + len(mask), 22)
    file.write_bytes(head + bmp + bytes(px) + mask)


def js_numbers(value: object) -> object:
    """Whole-number floats become ints, so json.dumps writes 1 where JSON.stringify writes 1 (not 1.0)."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return int(value)
    if isinstance(value, dict):
        return {k: js_numbers(v) for k, v in value.items()}
    if isinstance(value, list):
        return [js_numbers(v) for v in value]
    return value


def size_of(p: Path) -> int:
    if p.is_dir():
        return sum(size_of(c) for c in p.iterdir())
    return p.stat().st_size


def walk_dirs(d: Path) -> list[Path]:
    """Every folder below d (depth first, like the JS walk)."""
    out: list[Path] = []
    for e in sorted(d.iterdir()):
        if e.is_dir():
            out.append(e)
            out.extend(walk_dirs(e))
    return out


def crlf(s: str) -> str:
    return s.replace('\r\n', '\n').replace('\n', '\r\n')


def run(cmd: list[str], cwd: Path | None = None) -> None:
    subprocess.run(cmd, cwd=cwd, check=True)


def npm() -> str:
    exe = shutil.which('npm')
    if not exe:
        raise SystemExit('Node.js (npm) is needed to build the interface. Install it from https://nodejs.org.')
    return exe


# ---------- the embeddable Python ----------
def python_version() -> str:
    v = sys.version_info
    if v.releaselevel != 'final':
        raise SystemExit(f'Build with a released Python (this one is {sys.version.split()[0]}).')
    return f'{v.major}.{v.minor}.{v.micro}'


def embed_zip_name(version: str) -> str:
    return f'python-{version}-embed-amd64.zip'


def fetch_embeddable_python(version: str) -> Path:
    """Downloads the official embeddable Python into .cache/ once."""
    CACHE.mkdir(parents=True, exist_ok=True)
    name = embed_zip_name(version)
    target = CACHE / name
    if target.exists() and zipfile.is_zipfile(target):
        return target
    url = f'https://www.python.org/ftp/python/{version}/{name}'
    log(f'Downloading the embeddable Python {version} from python.org')
    part = target.with_suffix('.part')
    with urllib.request.urlopen(url, timeout=120) as r, part.open('wb') as f:
        shutil.copyfileobj(r, f)
    if not zipfile.is_zipfile(part):
        part.unlink(missing_ok=True)
        raise SystemExit(f'The download from {url} is not a zip file.')
    part.replace(target)
    return target


def check_signature(exe: Path) -> None:
    """The runtime must be the official build, signed by the Python Software Foundation."""
    ps = (
        f"$s = Get-AuthenticodeSignature -LiteralPath '{str(exe).replace(chr(39), chr(39) * 2)}'; "
        "Write-Output $s.Status; Write-Output $s.SignerCertificate.Subject"
    )
    out = subprocess.run(['powershell.exe', '-NoProfile', '-Command', ps], capture_output=True, text=True).stdout
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if not lines or lines[0] != 'Valid' or 'Python Software Foundation' not in ' '.join(lines[1:]):
        raise SystemExit(f'{exe} is not signed by the Python Software Foundation ({" / ".join(lines) or "no signature"}).')


def install_python(version: str, dest: Path) -> None:
    archive = fetch_embeddable_python(version)
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for member in z.namelist():
            # The official zip is flat; refuse anything that would land outside dest.
            if member.startswith(('/', '\\')) or '..' in Path(member).parts:
                raise SystemExit(f'Unexpected path in {archive.name}: {member}')
        z.extractall(dest)
    check_signature(dest / 'python.exe')
    check_signature(dest / 'pythonw.exe')
    xy = f'{sys.version_info.major}{sys.version_info.minor}'
    pth = dest / f'python{xy}._pth'
    # Only the standard library, the runtime folder itself and the app's own lib folder are importable.
    # "import site" stays off, so nothing from this PC's own Python installs can leak in.
    pth.write_text(
        f'python{xy}.zip\n.\n..\\..\\app\\lib\n\n# Uncomment to run site.main() automatically\n#import site\n',
        encoding='utf-8',
        newline='\r\n',
    )


# ---------- the app code: compiled, no source ----------
def build_lib(dest: Path) -> None:
    src = ROOT / 'saathi'
    missing = [m for m in APP_MODULES if not (src / f'{m}.py').exists()]
    missing += [f'{p}/__init__' for p in APP_SUBPACKAGES if not (src / p / '__init__.py').exists()]
    if missing:
        raise SystemExit(f'saathi/ is missing: {", ".join(m + ".py" for m in missing)}')
    dest.mkdir(parents=True, exist_ok=True)
    pkg = dest / 'saathi'
    pkg.mkdir()
    # Every top-level module of the package (APP_MODULES at least, plus any small helper module they
    # import) and the runtime subpackages; the others (kb, evaluation) are development tools and stay out.
    for f in sorted(src.glob('*.py')):
        shutil.copy2(f, pkg / f.name)
    for sub in APP_SUBPACKAGES:
        (pkg / sub).mkdir()
        for f in sorted((src / sub).glob('*.py')):
            shutil.copy2(f, pkg / sub / f.name)

    # Same versions as the build interpreter has, so the package runs what was tested here.
    from importlib import metadata

    specs = []
    for name in RUNTIME_LIBS:
        try:
            specs.append(f'{name}=={metadata.version(name)}')
        except metadata.PackageNotFoundError:
            specs.append(name)
    with tempfile.TemporaryDirectory(prefix='saathi-lib-') as tmp:
        run([sys.executable, '-m', 'pip', 'install', '--target', tmp, '--no-compile', '--only-binary=:all:',
             '--disable-pip-version-check', '--no-warn-script-location', *specs])
        for entry in Path(tmp).iterdir():
            if entry.name == 'bin':  # console-script launchers (.exe) aren't needed
                continue
            if entry.is_dir():
                shutil.copytree(entry, dest / entry.name)
            else:
                shutil.copy2(entry, dest / entry.name)

    # Not needed to run NumPy: its test suites (~12 MB) and the C sources f2py uses to build Fortran
    # extensions (a 'src' folder, which the safety checks below would reject).
    numpy_dir = dest / 'numpy'
    if numpy_dir.is_dir():
        for extra in sorted({*numpy_dir.rglob('tests'), numpy_dir / 'f2py' / 'src'}):
            if extra.is_dir():
                shutil.rmtree(extra)

    # Keep only the licences and metadata of each library.
    for info in dest.glob('*.dist-info'):
        for f in info.rglob('*'):
            if f.is_file():
                rel = f.relative_to(info)
                is_licence = rel.parts[0] in ('licenses', 'license_files') or f.name.upper().startswith(('LICENSE', 'LICENCE', 'COPYING', 'NOTICE', 'AUTHORS'))
                if not is_licence and f.name not in DIST_INFO_KEEP:
                    f.unlink()

    # Compile next to the sources (-b: foo.pyc beside foo.py, importable without the source), then drop the sources.
    run([sys.executable, '-m', 'compileall', '-b', '-q', str(dest)])
    for cache in [p for p in dest.rglob('__pycache__') if p.is_dir()]:
        shutil.rmtree(cache)
    for f in list(dest.rglob('*.py')) + list(dest.rglob('*.pyi')):
        f.unlink()


def build_interface() -> None:
    exe = npm()
    if not (WEB / 'node_modules').exists():
        log('Installing the interface packages (first time only)')
        run([exe, 'install', '--no-audit', '--no-fund'], cwd=WEB)
    run([exe, 'run', 'build'], cwd=WEB)


def copy_models(config: dict, with_models: bool) -> None:
    # Saathi's own fine-tuned model can't be downloaded from Ollama's library, so it is always bundled.
    bundle = [config['model'], config['embeddingModel']] if with_models else [config['model']] if config.get('customModel') else []
    if not bundle:
        return
    log(f'Copying the models: {", ".join(bundle)}')
    models_src = Path(os.environ['OLLAMA_MODELS']) if os.environ.get('OLLAMA_MODELS') else ROOT / 'models'
    for name in bundle:
        # Like the JS `const [repo, tag = 'latest'] = name.split(':')`: the default only applies when
        # there is no colon at all ("name:" gives an empty tag, "a:b:c" gives tag "b").
        parts = name.split(':')
        repo, tag = parts[0], (parts[1] if len(parts) > 1 else 'latest')
        # Downloaded models live under manifests/, models made with `ollama create` (Ollama 0.40+) under manifests-v2/.
        candidates = [
            Path('manifests', 'registry.ollama.ai', 'library', repo, tag),
            Path('manifests-v2', 'ollama.com', 'library', repo, tag),
        ]
        manifest_rel = next((rel for rel in candidates if (models_src / rel).exists()), None)
        if manifest_rel is None:
            raise SystemExit(f"Model {name} isn't installed in {models_src}.")
        manifest = json.loads((models_src / manifest_rel).read_text(encoding='utf-8'))
        (OUT / 'models' / manifest_rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(models_src / manifest_rel, OUT / 'models' / manifest_rel)
        (OUT / 'models' / 'blobs').mkdir(parents=True, exist_ok=True)
        for layer in [manifest['config'], *manifest['layers']]:
            blob = layer['digest'].replace(':', '-', 1)
            shutil.copy2(models_src / 'blobs' / blob, OUT / 'models' / 'blobs' / blob)


def ollama_runtime_dir() -> Path:
    """Where to copy Ollama from: OLLAMA_RUNTIME_DIR (a folder with ollama.exe and lib/ollama,
    e.g. an installed Saathi's runtime/ollama), else the normal Ollama install."""
    override = os.environ.get('OLLAMA_RUNTIME_DIR')
    return Path(override) if override else Path(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Ollama')


def copy_ollama() -> None:
    ollama_src = ollama_runtime_dir()
    if not (ollama_src / 'ollama.exe').exists():
        raise SystemExit('Install Ollama on this PC first; the package copies its runtime.')
    ollama_out = OUT / 'runtime' / 'ollama'
    (ollama_out / 'lib' / 'ollama').mkdir(parents=True, exist_ok=True)
    shutil.copy2(ollama_src / 'ollama.exe', ollama_out / 'ollama.exe')
    # Keep: CPU libraries, modern NVIDIA (CUDA 13) and Vulkan (AMD, Intel, older NVIDIA). Skip CUDA 12 and ROCm to save ~2.3 GB.
    skip = {'cuda_v12', 'rocm_v7_1', 'rocm'}
    for entry in (ollama_src / 'lib' / 'ollama').iterdir():
        if entry.name in skip or entry.name.startswith('rocm'):
            continue
        if entry.is_dir():
            shutil.copytree(entry, ollama_out / 'lib' / 'ollama' / entry.name)
        else:
            shutil.copy2(entry, ollama_out / 'lib' / 'ollama' / entry.name)


def copy_knowledge() -> None:
    log('Copying the knowledge base (exercise cards and open manuals only)')
    index = json.loads((ROOT / 'knowledge' / 'index' / 'index.json').read_text(encoding='utf-8'))
    books = {s['id'] for s in index['sources'] if s.get('kind') == 'book'}
    index['sources'] = [s for s in index['sources'] if s.get('kind') != 'book']
    index['items'] = [it for it in index['items'] if it.get('source') not in books]
    if books:
        log(f'Left out {len(books)} personal book(s) from the search index')
    (OUT / 'knowledge' / 'index').mkdir(parents=True, exist_ok=True)
    (OUT / 'knowledge' / 'index' / 'index.json').write_text(
        json.dumps(index, ensure_ascii=False, separators=(',', ':')), encoding='utf-8', newline='\n'
    )


def safety_checks() -> None:
    # Nothing personal slipped in.
    forbidden = {'therapist-data', 'eval', 'evaluation', 'training', 'books'}
    dirs = walk_dirs(OUT)
    bad = [str(d) for d in dirs if d.name in forbidden]
    if bad:
        raise SystemExit(f'Personal or private folders ended up in the package: {", ".join(bad)}')
    # ...and no readable source: the app code must only exist compiled.
    lib = OUT / 'app' / 'lib'
    sources = [str(f) for f in lib.rglob('*') if f.is_file() and f.suffix.lower() in ('.py', '.pyi', '.pyw')]
    if sources:
        raise SystemExit(f'Python source files ended up in the package: {", ".join(sources[:10])}')
    dev_tools = [str(d) for d in (lib / 'saathi').iterdir() if d.is_dir() and d.name not in APP_SUBPACKAGES]
    if dev_tools:
        raise SystemExit(f'Development folders ended up in the package: {", ".join(dev_tools)}')
    # (A library's licence files keep their source-tree layout inside its .dist-info folder, e.g.
    # numpy-*.dist-info/licenses/numpy/_core/src/highway/LICENSE; only licences are kept there.)
    src_dirs = [
        str(d) for d in dirs
        if d.name in ('node_modules', 'src', '__pycache__') and not any(part.endswith('.dist-info') for part in d.parts)
    ]
    if src_dirs:
        raise SystemExit(f'Source folders ended up in the package: {", ".join(src_dirs)}')
    exes = [str(f) for f in lib.rglob('*.exe')]
    if exes:
        raise SystemExit(f'Programs ended up in app\\lib: {", ".join(exes)}')
    # Compiled extensions are accepted only from NumPy's official wheel (they load under Smart App
    # Control); anywhere else in app\lib they would be unexpected native code.
    native = [
        str(f) for f in lib.rglob('*')
        if f.is_file() and f.suffix.lower() in NATIVE_SUFFIXES and f.relative_to(lib).parts[0] not in NATIVE_LIB_DIRS
    ]
    if native:
        raise SystemExit(f'Unexpected compiled libraries ended up in app\\lib: {", ".join(native[:10])}')
    if not (lib / 'numpy' / '__init__.pyc').exists():
        raise SystemExit('NumPy is missing from app\\lib (the retrieval code needs it).')


def _installed(name: str) -> bool:
    from importlib import metadata

    try:
        metadata.version(name)
        return True
    except metadata.PackageNotFoundError:
        return False


def dry_run(config: dict, with_models: bool) -> None:
    """Prints what the build would use, and whether it's all there, without building anything."""
    version = python_version()
    cached = CACHE / embed_zip_name(version)
    models_src = Path(os.environ['OLLAMA_MODELS']) if os.environ.get('OLLAMA_MODELS') else ROOT / 'models'
    ollama_src = ollama_runtime_dir() / 'ollama.exe'
    rows = [
        ('output folder', OUT, True),
        ('build Python', Path(sys.executable), True),
        (f'embeddable Python {version}', cached, cached.exists() or 'downloaded on first build'),
        ('saathi package', ROOT / 'saathi', all((ROOT / 'saathi' / f'{m}.py').exists() for m in APP_MODULES)
         and all((ROOT / 'saathi' / p / '__init__.py').exists() for p in APP_SUBPACKAGES)),
        ('NumPy (bundled)', Path(sys.executable), _installed('numpy')),
        ('interface', WEB, (WEB / 'package.json').exists()),
        ('npm', Path(shutil.which('npm') or 'npm'), bool(shutil.which('npm'))),
        ('config', ROOT / 'config.json', True),
        ('search index', ROOT / 'knowledge' / 'index' / 'index.json', (ROOT / 'knowledge' / 'index' / 'index.json').exists()),
        ('Ollama', ollama_src, ollama_src.exists()),
        ('models from', models_src, models_src.exists()),
    ]
    for label, p, ok in rows:
        state = ok if isinstance(ok, str) else ('ok' if ok else 'MISSING')
        print(f'  {label:<28} {state:<26} {p}')
    bundle = [config['model'], config['embeddingModel']] if with_models else [config['model']] if config.get('customModel') else []
    print(f'  models to bundle: {", ".join(bundle) or "none"}')


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='Builds the Saathi desktop package for Windows (release/Saathi).')
    parser.add_argument('--with-models', action='store_true', help='include the downloadable models too')
    parser.add_argument('--zip', action='store_true', help='also make release/Saathi-windows.zip')
    parser.add_argument('--dry-run', action='store_true', help='only check what the build would use')
    args = parser.parse_args(argv)
    config = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))

    if sys.platform != 'win32':
        raise SystemExit('This build script makes the Windows package. Run it on Windows.')
    if args.dry_run:
        dry_run(config, args.with_models)
        return

    version = python_version()

    # ---------- start clean ----------
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)

    log('Building the interface')
    build_interface()

    log('Copying the interface')
    shutil.copytree(WEB / 'dist', OUT / 'web' / 'dist')
    (OUT / 'app').mkdir(parents=True, exist_ok=True)
    make_icon(OUT / 'app' / 'saathi.ico')
    (OUT / 'config.json').write_text(json.dumps(js_numbers(config), indent=2, ensure_ascii=False), encoding='utf-8', newline='\n')

    # The app code and its libraries, compiled: the package holds no readable source code.
    log('Compiling the app code and its libraries')
    build_lib(OUT / 'app' / 'lib')

    copy_knowledge()

    log('Copying the runtimes (signed official builds)')
    install_python(version, OUT / 'runtime' / 'python')
    copy_ollama()

    copy_models(config, args.with_models)

    log('Writing the launcher and notes')
    (OUT / 'Saathi.cmd').write_bytes(
        b'@echo off\r\nrem Opens Saathi. After the first run you can also use the Saathi shortcut on your Desktop or Start menu.\r\n'
        b'start "" "%~dp0runtime\\python\\pythonw.exe" -m saathi.launcher\r\n'
    )
    # Install Saathi.cmd copies the package into this Windows user's own folder (%LOCALAPPDATA%\Programs\Saathi),
    # which other standard users of the PC can't open. Uninstall Saathi.cmd removes it again (never the data folder).
    def copy_text(src: str, dest: str, to_crlf: bool = True) -> None:
        # Decode the bytes directly: read_text() would translate line endings (CRLF and lone CR to LF),
        # which the JS readFileSync never did.
        text = (HERE / src).read_bytes().decode('utf-8')
        (OUT / dest).write_bytes((crlf(text) if to_crlf else text).encode('utf-8'))

    copy_text('install.cmd', 'Install Saathi.cmd')
    copy_text('uninstall.cmd', 'Uninstall Saathi.cmd')
    copy_text('HOW-TO-USE.txt', 'How to use Saathi.txt')
    copy_text('THIRD-PARTY-NOTICES.txt', 'THIRD-PARTY-NOTICES.txt', to_crlf=False)

    # ---------- safety check: nothing personal slipped in ----------
    safety_checks()

    log(f'Package ready: {OUT} ({size_of(OUT) / 1e9:.2f} GB)')

    if args.zip:
        zip_file = ROOT / 'release' / 'Saathi-windows.zip'
        zip_file.unlink(missing_ok=True)
        log('Zipping (this takes a few minutes)')
        # Windows' own tar (bsdtar) writes zip files. A GNU tar earlier in PATH (e.g. from Git) can't, and misreads "D:" as a host.
        tar = Path(os.environ.get('SystemRoot', 'C:\\Windows'), 'System32', 'tar.exe')
        run([str(tar), '-a', '-c', '-f', str(zip_file), '-C', str(OUT.parent), 'Saathi'])
        log(f'Zip ready: {zip_file} ({zip_file.stat().st_size / 1e9:.2f} GB)')


if __name__ == '__main__':
    main()

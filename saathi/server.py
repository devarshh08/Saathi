"""The local web server: the HTTP API the interface talks to, plus the built interface itself.

Same routes, request checks, JSON answers and status codes as the Express server it
replaces. Replies stream as NDJSON (one JSON event per line). It listens on 127.0.0.1 only.

Run it with ``python -m saathi [--open] [--port N]``.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import math
import os
import re
import sys
import time
import traceback
import webbrowser
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable
from urllib.parse import quote

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from . import casefile as cf
from . import datafolder as DF
from . import knowledge as K
from . import sessions as S
from .casefile import _js_integer, js_len, js_trim
from .config import DATA_DIR, DIST_DIR, config
from .errors import HttpError
from .ollama import ollama_status, pull_model

BODY_LIMIT = 256 * 1024  # express.json({ limit: '256kb' })
HEARTBEAT_TIMEOUT_S = 45
_MISSING = object()


class _State:
    data_ready: bool = False
    last_beat: float = 0.0  # time of the last heartbeat from the desktop window; 0 = none yet
    server: uvicorn.Server | None = None


state = _State()


# ---------- helpers ----------


class JsonResponse(JSONResponse):
    """res.json(): compact JSON, 'application/json; charset=utf-8'."""

    media_type = 'application/json; charset=utf-8'


def _json(data: Any, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status_code=status)


def _defined(d: dict[str, Any]) -> dict[str, Any]:
    """Drops missing values, as JSON.stringify drops undefined properties."""
    return {k: v for k, v in d.items() if v is not _MISSING}


def _truthy(v: Any) -> bool:
    """JavaScript's Boolean(v) for a JSON value."""
    return DF._truthy(v)


def _mood(v: Any) -> int | None:
    """A whole number from 1 to 10, else None."""
    n = _js_integer(v)
    return n if n is not None and 1 <= n <= 10 else None


def _get(body: Any, key: str) -> Any:
    """req.body?.[key]: None unless the body is a JSON object with that key."""
    return body.get(key) if isinstance(body, dict) else None


def _well_formed(text: str) -> str:
    # A lone surrogate (possible in JSON) can't be written as UTF-8; Node turns it into U+FFFD.
    return re.sub('[\ud800-\udfff]', '\ufffd', text)


async def _body(request: Request) -> Any:
    """The parsed JSON body, like express.json(): None unless the content type is JSON."""
    ctype = request.headers.get('content-type')
    if not ctype:
        return None
    mime, _, params = ctype.partition(';')
    if mime.strip().lower() != 'application/json':
        return None
    m = re.search(r'charset\s*=\s*"?([^";]+)"?', params, re.IGNORECASE)
    if m and not m.group(1).strip().lower().startswith('utf-'):
        raise HttpError(415, f'unsupported charset "{m.group(1).strip().upper()}"')
    length = request.headers.get('content-length')
    if length and length.isdigit() and int(length) > BODY_LIMIT:
        raise HttpError(413, 'request entity too large')
    raw = await request.body()
    if len(raw) > BODY_LIMIT:
        raise HttpError(413, 'request entity too large')
    if not raw:
        return None
    text = raw.decode('utf-8', errors='replace')
    first = js_trim(text)[:1]
    if first not in ('{', '['):
        # express.json is strict: only objects and arrays.
        raise HttpError(400, f'Unexpected token {first!r} in JSON at position 0')
    try:
        return json.loads(text)
    except ValueError as err:
        raise HttpError(400, str(err)) from None


def _route(fn: Callable[[Request], Awaitable[Response]]) -> Callable[[Request], Awaitable[Response]]:
    """Turns errors into JSON answers, like the Express error handler."""

    async def endpoint(request: Request) -> Response:
        try:
            return await fn(request)
        except HttpError as err:
            return _json({'error': err.message}, err.status)
        except Exception as err:
            traceback.print_exc()
            return _json({'error': f'Something went wrong: {err}'}, 500)

    return endpoint


async def _close_quietly(gen: Any) -> None:
    aclose = getattr(gen, 'aclose', None)
    if aclose is None:
        return
    try:
        await aclose()
    except BaseException:
        pass


class NdjsonResponse(StreamingResponse):
    """A stream of JSON events, one per line.

    The event generator is always closed when the response ends, also when the client
    disconnects, so the session's busy flag is released and Ollama stops generating.
    """

    def __init__(self, events: AsyncIterator[dict[str, Any]], no_cache: bool = True) -> None:
        self.events = events
        super().__init__(
            self._encode(events),
            media_type='application/x-ndjson; charset=utf-8',
            headers={'cache-control': 'no-cache'} if no_cache else None,
        )

    @staticmethod
    async def _encode(events: AsyncIterator[dict[str, Any]]) -> AsyncIterator[bytes]:
        async for ev in events:
            yield (json.dumps(ev, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await _close_quietly(self.body_iterator)
            await _close_quietly(self.events)


def _express_404(method: str, path: str) -> Response:
    """Express's own 'Cannot GET /x' page, for paths nothing handles."""
    def esc(s: str) -> str:  # escape-html
        return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('"', '&quot;').replace("'", '&#39;')

    body = (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>Error</title>\n</head>\n<body>\n'
        f'<pre>Cannot {esc(method)} {esc(quote(path, safe="/:@!$&\'()*+,;=-._~%?#[]"))}</pre>\n'
        '</body>\n</html>\n'
    )
    return Response(
        body,
        status_code=404,
        media_type='text/html; charset=utf-8',
        headers={'content-security-policy': "default-src 'none'", 'x-content-type-options': 'nosniff'},
    )


async def _not_found(request: Request, _exc: Exception | None) -> Response:
    # Express shows the path as the client sent it (not the lower-cased one _ExpressPaths routes by).
    raw = request.scope.get('raw_path')
    return _express_404(request.method, raw.decode('latin-1') if raw else request.url.path)


# ---------- status ----------


@_route
async def status(_request: Request) -> Response:
    return _json(
        _defined(
            {
                **(await ollama_status()),
                'model': config.get('model', _MISSING),
                'customModel': _truthy(config.get('customModel')),
                'embeddingModel': config.get('embeddingModel', _MISSING),
                'companionName': config.get('companionName', _MISSING),
                'crisisResources': config.get('crisisResources', _MISSING),
                'desktop': DF.DESKTOP,
                'needsSetup': not state.data_ready,
                'dataDir': str(cf.get_data_dir()) if state.data_ready else None,
            }
        )
    )


# ---------- data folder setup ----------


@_route
async def setup(_request: Request) -> Response:
    return _json(
        {
            'desktop': DF.DESKTOP,
            'device': DF.device_name(),
            'dataDir': str(cf.get_data_dir()) if state.data_ready else None,
            'current': DF.inspect_folder(cf.get_data_dir()) if state.data_ready else None,
        }
    )


@_route
async def setup_pick(request: Request) -> Response:
    body = await _body(request)
    title = (
        'Choose your existing Saathi data folder'
        if _get(body, 'purpose') == 'existing'
        else 'Choose where to keep your Saathi data'
    )
    dir = await DF.pick_folder(title)
    return _json({'dir': dir, 'info': DF.inspect_folder(dir) if dir else None})


@_route
async def setup_inspect(request: Request) -> Response:
    body = await _body(request)
    raw = _get(body, 'dir')
    dir = js_trim(raw) if isinstance(raw, str) else ''
    if not dir:
        return _json({'error': 'Enter a folder path.'}, 400)
    return _json({'info': DF.inspect_folder(dir)})


def _js_str(v: Any) -> str:
    """A JSON value as a template literal shows it."""
    if v is _MISSING:
        return 'undefined'
    if v is None:
        return 'null'
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (dict,)):
        return '[object Object]'
    if isinstance(v, list):
        return ','.join('' if x is None else _js_str(x) for x in v)
    return str(v)


@_route
async def setup_use(request: Request) -> Response:
    body = await _body(request)
    if S.any_busy():
        return _json({'error': 'Wait for the current reply or notes to finish first.'}, 409)
    raw = _get(body, 'dir')
    raw = js_trim(raw) if isinstance(raw, str) else ''
    if not raw:
        return _json({'error': 'Choose a folder first.'}, 400)
    mode = 'existing' if _get(body, 'mode') == 'existing' else 'new'
    dir = os.path.abspath(raw)
    info = DF.inspect_folder(dir)

    if info.get('isFile'):
        return _json({'error': 'That is a file, not a folder.'}, 400)
    if info.get('exists') and not info.get('writable'):
        return _json({'error': "Saathi can't write to that folder. Choose another one."}, 400)
    if info.get('newerFormat'):
        return _json({'error': 'This folder was made by a newer version of Saathi. Update the app first.'}, 400)

    if mode == 'existing':
        if not info.get('isSaathi'):
            return _json(
                {
                    'error': "That folder doesn't contain Saathi data. Choose the folder that has profile.md and a sessions folder in it."
                },
                400,
            )
        if info.get('inUseElsewhere') and not _truthy(_get(body, 'force')):
            other = info['lastOpenedBy']
            device = other.get('device', _MISSING) if isinstance(other, dict) else _MISSING
            return _json(
                {
                    'error': f"This folder was in use on {_js_str(device)} a few minutes ago. If Saathi is still open there, close it first so the two don't overwrite each other.",
                    'inUseElsewhere': True,
                },
                409,
            )
    elif info.get('exists') and not info.get('empty') and not info.get('isSaathi'):
        # Don't scatter files into a folder that already holds other things.
        dir = os.path.join(dir, 'Saathi data')

    DF.use_folder(dir)
    S.reset_live()
    if DF.DESKTOP:
        DF.write_settings({'dataDir': dir})
    state.data_ready = True
    return _json({'dataDir': dir, 'info': DF.inspect_folder(dir)})


# ---------- first-run model download ----------


async def _download_events() -> AsyncIterator[dict[str, Any]]:
    try:
        st = await ollama_status()
        if not st['running']:
            raise RuntimeError("The model runtime isn't running. Restart Saathi.")
        # Saathi's own fine-tuned model isn't in Ollama's library: it ships inside the package.
        if not st['modelInstalled'] and _truthy(config.get('customModel')):
            raise RuntimeError(
                "Saathi's language model is missing from this copy (it lives in the package's models folder). Get a fresh copy of the package."
            )
        needed = [
            m
            for m in (
                not st['modelInstalled'] and config.get('model'),
                not st['embeddingInstalled'] and config.get('embeddingModel'),
            )
            if _truthy(m)
        ]
        for model in needed:
            async with contextlib.aclosing(pull_model(model)) as progress:
                async for ev in progress:
                    out: dict[str, Any] = {'type': 'progress', 'model': model}
                    if 'status' in ev:
                        out['status'] = ev['status']
                    out['completed'] = ev['completed'] if ev.get('completed') is not None else 0
                    out['total'] = ev['total'] if ev.get('total') is not None else 0
                    yield out
        yield {'type': 'done'}
    except Exception as err:
        yield {'type': 'error', 'message': str(err)}


@_route
async def models_download(request: Request) -> Response:
    await _body(request)
    return NdjsonResponse(_download_events(), no_cache=False)


# ---------- case file and sessions ----------


@_route
async def casefile(_request: Request) -> Response:
    profile = cf.read_profile()
    homework = cf.read_homework()
    sessions = cf.list_sessions()
    open_ = await S.open_session()
    return _json({'profile': profile, 'homework': homework, 'sessions': sessions, 'openSession': open_})


@_route
async def session_get(request: Request) -> Response:
    id = request.path_params['id']
    if not cf.session_exists(id):
        return _json({'error': 'Unknown session.'}, 404)
    return _json({**cf.read_session(id), 'notes': cf.read_notes(id)})


@_route
async def session_start(request: Request) -> Response:
    body = await _body(request)
    id = await S.start_session(_mood(_get(body, 'mood')))
    return _json({'id': id})


@_route
async def session_opening(request: Request) -> Response:
    await _body(request)
    return NdjsonResponse(await S.opening(request.path_params['id']))


@_route
async def session_message(request: Request) -> Response:
    body = await _body(request)
    raw = _get(body, 'text')
    text = _well_formed(js_trim(raw)) if isinstance(raw, str) else ''
    if not text:
        return _json({'error': 'Write something first.'}, 400)
    if js_len(text) > 8000:
        return _json({'error': 'That message is too long. Try splitting it up.'}, 400)
    return NdjsonResponse(await S.reply(request.path_params['id'], text))


@_route
async def session_end(request: Request) -> Response:
    body = await _body(request)
    return _json(await S.end_session(request.path_params['id'], _mood(_get(body, 'mood'))))


@_route
async def library(_request: Request) -> Response:
    info = K.index_info()
    keys = ('id', 'title', 'license', 'passages', 'kind')
    sources = [{k: s[k] for k in keys if k in s} for s in info['sources']] if info else []
    return _json({'cards': K.list_cards(), 'sources': sources})


@_route
async def homework(request: Request) -> Response:
    body = await _body(request)
    cf.set_homework_done(_get(body, 'line'), _truthy(_get(body, 'done')))
    return _json({'homework': cf.read_homework()})


# ---------- desktop app: stop when the window has closed ----------


@_route
async def heartbeat(request: Request) -> Response:
    await _body(request)
    state.last_beat = time.time()
    return _json({'ok': True})


async def _watch_window() -> None:
    """Desktop mode: stop once the window's heartbeat has been missing for 45 seconds and nothing is busy."""
    while True:
        await asyncio.sleep(5)
        if state.last_beat and time.time() - state.last_beat > HEARTBEAT_TIMEOUT_S and not S.any_busy():
            print('Window closed; stopping.', flush=True)
            if state.server is not None:
                state.server.should_exit = True
            else:
                os._exit(0)
            return


@contextlib.asynccontextmanager
async def _lifespan(_app: Starlette) -> AsyncIterator[None]:
    watcher = asyncio.create_task(_watch_window()) if DF.DESKTOP else None
    try:
        yield
    finally:
        if watcher:
            watcher.cancel()


# ---------- the interface (web/dist) ----------


def _static(dist: Path) -> Callable[[Request], Awaitable[Response]]:
    """express.static(dist) followed by the single-page-app fallback for non-/api/ paths."""
    root = dist.resolve()
    index = root / 'index.html'
    cache = {'cache-control': 'public, max-age=0'}

    async def endpoint(request: Request) -> Response:
        path = request.url.path
        parts = [p for p in path.split('/') if p]
        # Dot files are ignored and '..' never leaves the folder, as in serve-static.
        if not any(p.startswith('.') for p in parts):
            target = root.joinpath(*parts) if parts else root
            try:
                target = target.resolve()
                inside = target == root or root in target.parents
            except OSError:
                inside = False
            if inside and target.is_file():
                return FileResponse(target, headers=cache)
            if inside and target.is_dir():
                if not path.endswith('/'):
                    return RedirectResponse(path + '/', status_code=301)
                if (target / 'index.html').is_file():
                    return FileResponse(target / 'index.html', headers=cache)
        if not path.startswith('/api/'):
            return FileResponse(index, headers=cache)
        return await _not_found(request, None)

    return endpoint


# ---------- the app ----------

GUARDED = ('/api/casefile', '/api/sessions', '/api/homework')


class _ExpressPaths:
    """Express matches routes case-insensitively and ignores a trailing slash; so does this.

    It also answers 409 for case-file routes until a data folder has been chosen.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] == 'http':
            path: str = scope['path']
            if path[:5].lower() == '/api/':
                segs = path.split('/')
                low = [s.lower() for s in segs]
                if len(low) > 3 and low[2] == 'sessions':
                    low[3] = segs[3]  # the session id keeps its spelling
                path = '/'.join(low)
                if path.endswith('/'):
                    path = path[:-1]
                scope = {**scope, 'path': path}
            if not state.data_ready and any(path == g or path.startswith(g + '/') for g in GUARDED):
                res = _json({'error': 'Choose where to keep your data first.', 'needsSetup': True}, 409)
                await res(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app() -> Starlette:
    """Picks the data folder, loads the knowledge base and builds the app."""
    # Development uses the project's therapist-data/ folder. The desktop app uses the folder you
    # chose (saved per device); with none yet, the interface shows the setup screen first.
    start_dir = DF.startup_folder(DATA_DIR)
    if start_dir:
        DF.use_folder(start_dir)
    state.data_ready = bool(start_dir)

    kb = K.load_index()
    if kb:
        info = K.index_info() or {}
        print(f"Knowledge base: {info.get('cards')} cards, {info.get('passages')} passages.", flush=True)
    else:
        print('No knowledge base yet. Run `python -m saathi.kb.ingest` to build one.', flush=True)

    routes = [
        Route('/api/status', status, methods=['GET']),
        Route('/api/setup', setup, methods=['GET']),
        Route('/api/setup/pick', setup_pick, methods=['POST']),
        Route('/api/setup/inspect', setup_inspect, methods=['POST']),
        Route('/api/setup/use', setup_use, methods=['POST']),
        Route('/api/models/download', models_download, methods=['POST']),
        Route('/api/casefile', casefile, methods=['GET']),
        Route('/api/sessions/{id}', session_get, methods=['GET']),
        Route('/api/sessions', session_start, methods=['POST']),
        Route('/api/sessions/{id}/opening', session_opening, methods=['POST']),
        Route('/api/sessions/{id}/messages', session_message, methods=['POST']),
        Route('/api/sessions/{id}/end', session_end, methods=['POST']),
        Route('/api/library', library, methods=['GET']),
        Route('/api/homework', homework, methods=['PATCH']),
        Route('/api/heartbeat', heartbeat, methods=['POST']),
    ]
    if DIST_DIR.exists():
        routes.append(Route('/{path:path}', _static(DIST_DIR), methods=['GET']))

    app = Starlette(
        routes=routes,
        lifespan=_lifespan,
        exception_handlers={404: _not_found, 405: _not_found},
    )
    app.router.redirect_slashes = False
    app.add_middleware(_ExpressPaths)
    return app


def _env_port() -> int | None:
    """Number(process.env.PORT), if it is a usable port."""
    raw = os.environ.get('PORT')
    if raw is None:
        return None
    try:
        n = float(js_trim(raw) or '0')
    except ValueError:
        return None
    return int(n) if n and math.isfinite(n) else None


class _Server(uvicorn.Server):
    """uvicorn's server, printing the start-up lines once it is listening."""

    def __init__(self, config_: uvicorn.Config, on_listen: Callable[[], None]) -> None:
        super().__init__(config_)
        self.on_listen = on_listen

    async def startup(self, sockets: Any = None) -> None:
        await super().startup(sockets)
        if self.started:
            self.on_listen()


def run(port: int | None = None, open_browser: bool = False) -> None:
    """Starts the server on 127.0.0.1 and blocks until it stops.

    PORT lets the evaluation and the desktop app run their own copies without clashing.
    """
    app = create_app()
    port = port or _env_port() or int(config['port'])
    url = f'http://127.0.0.1:{port}'

    def on_listen() -> None:
        print(f"{config['companionName']} is running at {url}", flush=True)
        print(
            f'Data folder: {cf.get_data_dir()}' if state.data_ready else 'No data folder yet: the app will ask for one.',
            flush=True,
        )
        if open_browser:
            webbrowser.open(url)

    server = _Server(
        uvicorn.Config(
            app,
            host='127.0.0.1',
            port=port,
            log_level='warning',
            access_log=False,
            timeout_graceful_shutdown=5,
        ),
        on_listen,
    )
    state.server = server
    try:
        server.run()
    finally:
        state.server = None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog='python -m saathi', description='Runs the Saathi app server.')
    parser.add_argument('--open', action='store_true', help='open the app in the browser once it is running')
    parser.add_argument('--port', type=int, default=None, help='port to listen on (default: $PORT or config.json)')
    args, _unknown = parser.parse_known_args(argv)
    try:
        run(port=args.port, open_browser=args.open)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main(sys.argv[1:])

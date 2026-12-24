"""Thin client for the local Ollama server (http://127.0.0.1:11434)."""

from __future__ import annotations

import asyncio
import codecs
import json
import os
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import config

_MISSING = object()


def _base() -> str:
    """Ollama's address, read at call time so the desktop launcher can change it first."""
    return os.environ.get('OLLAMA_URL') or 'http://127.0.0.1:11434'


def _client() -> httpx.AsyncClient:
    """A client without timeouts that ignores proxy settings (HTTP_PROXY or the Windows
    system proxy), like Node's fetch: Ollama is always on this computer."""
    return httpx.AsyncClient(timeout=None, trust_env=False)


def _js_truthy(value: Any) -> bool:
    """JavaScript truthiness ({} and [] are true; '', 0, NaN, null are false)."""
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)):
        return value == value and value != 0
    if isinstance(value, str):
        return value != ''
    return True


def _defined(d: dict[str, Any]) -> dict[str, Any]:
    """Drops missing values, as JSON.stringify drops undefined ones."""
    return {k: v for k, v in d.items() if v is not _MISSING}


def _base_options(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    return _defined(
        {
            'num_ctx': config.get('contextTokens', _MISSING),
            'temperature': config.get('temperature', _MISSING),
            'top_p': 0.8,
            'top_k': 20,
            **(overrides or {}),
        }
    )


def _body(messages: list[dict[str, Any]], options: dict[str, Any] | None, format: Any, stream: bool) -> bytes:
    # keep_alive keeps the model loaded between replies; reloading it takes ~15 seconds.
    b = _defined(
        {
            'model': config.get('model', _MISSING),
            'messages': messages,
            'stream': stream,
            'think': config.get('think', _MISSING),
            'keep_alive': '30m',
            'options': _base_options(options),
        }
    )
    if _js_truthy(format):
        b['format'] = format
    # Compact and unescaped, byte for byte what JSON.stringify sends.
    return json.dumps(b, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


_HEADERS = {'content-type': 'application/json'}

# JavaScript String.prototype.trim() whitespace.
_JS_WS = '\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'
_THINK_BLOCK = re.compile(r'<think>[\s\S]*?</think>')
_THINK_OPEN = re.compile(r'\A<think>[\s\S]*\Z')


def clean_reply(text: str) -> str:
    """Removes any reasoning the model leaks into its visible answer."""
    text = _THINK_BLOCK.sub('', text)
    text = _THINK_OPEN.sub('', text)
    return text.strip(_JS_WS)


async def _ndjson(res: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """Yields the JSON objects of a newline-delimited JSON response as they arrive."""
    # utf-8-sig: TextDecoder drops a leading byte-order mark, as this does.
    decoder = codecs.getincrementaldecoder('utf-8-sig')(errors='replace')
    buf = ''
    async for chunk in res.aiter_bytes():
        buf += decoder.decode(chunk)
        while (nl := buf.find('\n')) >= 0:
            line = buf[:nl].strip(_JS_WS)
            buf = buf[nl + 1 :]
            if not line:
                continue
            obj = json.loads(line)
            if obj is None:
                raise TypeError("Cannot read properties of null (reading 'error')")
            # A JSON value that isn't an object has no fields in JS ({}.error is undefined).
            yield obj if isinstance(obj, dict) else {}


async def stream_chat(messages: list[dict[str, Any]], options: dict[str, Any] | None = None) -> AsyncIterator[str]:
    """Streams the reply token by token.

    Closing the generator early (``aclose()``) closes the connection, which stops Ollama
    generating, like aborting the fetch in the JS version. Raises RuntimeError on Ollama errors.
    """
    async with _client() as client:
        async with client.stream(
            'POST', f'{_base()}/api/chat', content=_body(messages, options, None, True), headers=_HEADERS
        ) as res:
            if not res.is_success:
                await res.aread()
                raise RuntimeError(f'Ollama returned {res.status_code}: {res.text}')
            async for obj in _ndjson(res):
                if _js_truthy(obj.get('error')):
                    raise RuntimeError(_js_str(obj['error']))
                message = obj.get('message')
                content = message.get('content') if isinstance(message, dict) else None
                if content:
                    yield content
                if obj.get('done'):
                    return


async def chat(messages: list[dict[str, Any]], options: dict[str, Any] | None = None, format: Any = None) -> str:
    """Returns the whole reply at once (cleaned of any leaked reasoning)."""
    async with _client() as client:
        res = await client.post(
            f'{_base()}/api/chat', content=_body(messages, options, format, False), headers=_HEADERS
        )
    if not res.is_success:
        raise RuntimeError(f'Ollama returned {res.status_code}: {res.text}')
    data = res.json()
    if isinstance(data, dict) and _js_truthy(data.get('error')):
        raise RuntimeError(_js_str(data['error']))
    message = data.get('message') if isinstance(data, dict) else None
    content = message.get('content') if isinstance(message, dict) else None
    return clean_reply('' if content is None else content)


def _js_str(value: Any) -> str:
    """String(value) as JavaScript's Error constructor would make it."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, dict):
        return '[object Object]'
    return str(value)


def _tag(name: str) -> str:
    return name if ':' in name else f'{name}:latest'


async def ollama_status() -> dict[str, bool]:
    """Whether Ollama is running and has the chat and embedding models."""
    down = {'running': False, 'modelInstalled': False, 'embeddingInstalled': False}
    try:
        # The whole request must finish within 3 seconds (AbortSignal.timeout(3000) in the JS).
        async with asyncio.timeout(3):
            async with _client() as client:
                res = await client.get(f'{_base()}/api/tags')
                if not res.is_success:
                    return down
                data = res.json()
        if data is None:
            raise TypeError('response is null')
        # `const { models = [] } = ...`: the default applies only when the key is missing.
        models = data.get('models', []) if isinstance(data, dict) else []
        if models is None:
            raise TypeError('models is null')

        def has(name: str) -> bool:
            return any(
                isinstance(m, dict) and (m.get('name') == _tag(name) or m.get('model') == _tag(name)) for m in models
            )

        return {'running': True, 'modelInstalled': has(config['model']), 'embeddingInstalled': has(config['embeddingModel'])}
    except Exception:
        return down


async def pull_model(name: str) -> AsyncIterator[dict[str, Any]]:
    """Downloads a model through Ollama, yielding its progress events ({status, completed, total}).

    Needs the internet once; afterwards everything runs offline. Closing the generator
    early cancels the download.
    """
    async with _client() as client:
        body = json.dumps({'model': name, 'stream': True}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        async with client.stream('POST', f'{_base()}/api/pull', content=body, headers=_HEADERS) as res:
            if not res.is_success:
                await res.aread()
                raise RuntimeError(f'Download failed ({res.status_code}): {res.text}')
            async for ev in _ndjson(res):
                if _js_truthy(ev.get('error')):
                    raise RuntimeError(_js_str(ev['error']))
                yield ev

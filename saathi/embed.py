"""Text embeddings from a small local model (EmbeddingGemma by default).

They run on the CPU (num_gpu: 0) so the chat model keeps the GPU to itself.
Vectors are stored in the knowledge index as base64 of little-endian float32,
exactly as the JavaScript version wrote them (Float32Array -> Buffer -> base64).
"""

from __future__ import annotations

import base64
import json
import math
import os
import sys
from array import array
from collections.abc import Sequence

import httpx

from .config import config


def _base() -> str:
    return os.environ.get('OLLAMA_URL') or 'http://127.0.0.1:11434'


# EmbeddingGemma expects these task prefixes.
def as_query(q: str) -> str:
    return f'task: search result | query: {q}'


def as_document(text: str, title: str | None) -> str:
    return f"title: {title or 'none'} | text: {text}"


def _normalise(v: Sequence[float]) -> list[float]:
    """Scales to length 1 and rounds to float32, like Float32Array.from(v, x => x / n)."""
    n = 0.0
    for x in v:  # plain left-to-right sum, as in the JS
        n += x * x
    n = math.sqrt(n)
    if not n or n != n:  # `Math.sqrt(n) || 1`: 0 and NaN both fall back to 1
        n = 1.0
    return array('f', [x / n for x in v]).tolist()


async def embed(texts: list[str]) -> list[list[float]]:
    """Embeds several texts in one request. Returns L2-normalised float32 vectors."""
    body = {
        'model': config['embeddingModel'],
        'input': texts,
        'truncate': True,
        'keep_alive': '30m',
        'options': {'num_gpu': 0},
    }
    # trust_env=False: ignore HTTP_PROXY / the Windows system proxy, like Node's fetch.
    async with httpx.AsyncClient(timeout=None, trust_env=False) as client:
        res = await client.post(
            f'{_base()}/api/embed',
            content=json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8'),
            headers={'content-type': 'application/json'},
        )
    if not res.is_success:
        raise RuntimeError(f'Embedding failed ({res.status_code}): {res.text}')
    return [_normalise(e) for e in res.json()['embeddings']]


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    """Dot product; equals cosine similarity for normalised vectors.

    Runs over a's length, like the JS loop: a shorter b gives NaN (undefined * x).
    """
    if len(a) == len(b):
        return math.sumprod(a, b)
    if len(a) > len(b):
        return math.nan
    return math.sumprod(a, b[: len(a)])


def to_base64(vec: Sequence[float]) -> str:
    """float32 little-endian bytes, base64-encoded."""
    arr = array('f', vec)
    if sys.byteorder == 'big':
        arr.byteswap()
    return base64.b64encode(arr.tobytes()).decode('ascii')


def from_base64(s: str) -> array:
    """The inverse of to_base64: a compact array('f') of float32 values."""
    s = s.strip()
    raw = base64.b64decode(s + '=' * (-len(s) % 4))
    arr = array('f')
    arr.frombytes(raw)  # raises ValueError if the length isn't a multiple of 4, like Float32Array
    if sys.byteorder == 'big':
        arr.byteswap()
    return arr

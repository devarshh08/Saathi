"""Documents: the units the retriever searches over.

The knowledge index (``knowledge/index/index.json``, built by ``python -m saathi.kb.ingest``)
holds two kinds of item: short exercise *cards* written for Saathi and *passages* chunked from
clinician manuals. Each item becomes a :class:`Document`; its embedding is decoded from base64
(little-endian float32) into one row of a NumPy matrix for the vector store.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from ._js import MISSING, js_str

Kind = Literal['card', 'passage']


@dataclass(frozen=True, eq=False)
class Document:
    """One searchable item.

    ``raw`` is the index item as stored (without its vector). Retrieval hits expose it as
    ``hit['it']``, so code written against the original dict-based index keeps working.
    """

    id: str
    kind: Kind
    title: str | None
    text: str
    meta: dict[str, Any] = field(default_factory=dict)
    source: str | None = None
    page: int | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_item(cls, item: dict[str, Any]) -> Document:
        """Builds a Document from one ``index.json`` item (the ``vec`` field is left out of ``raw``)."""
        raw = {k: v for k, v in item.items() if k != 'vec'}
        meta = item.get('meta')
        return cls(
            id=str(item.get('id', '')),
            kind=item.get('kind'),  # type: ignore[arg-type]
            title=item.get('title'),
            text=item.get('text') or '',
            meta=meta if isinstance(meta, dict) else {},
            source=item.get('source'),
            page=item.get('page'),
            raw=raw,
        )

    def keyword_text(self) -> str:
        """The text keyword search indexes: title, card keywords and body.

        Formatted exactly as the original JavaScript template literal
        ``${title} ${keywords ?? ''} ${text}`` (so a missing title reads 'undefined').
        """
        meta = self.raw.get('meta')
        keywords = meta.get('keywords') if isinstance(meta, dict) else None
        return f"{js_str(self.raw.get('title', MISSING))} {'' if keywords is None else js_str(keywords)} {js_str(self.raw.get('text', MISSING))}"


def decode_vector(b64: str) -> np.ndarray:
    """Decodes a base64 string of little-endian float32 values into a float32 vector.

    Raises ValueError if the byte length is not a multiple of 4.
    """
    s = b64.strip()
    raw = base64.b64decode(s + '=' * (-len(s) % 4))
    return np.frombuffer(raw, dtype='<f4').astype(np.float32)


def read_index(path: str | Path) -> dict[str, Any]:
    """Reads ``index.json`` as a plain dict."""
    return json.loads(Path(path).read_text(encoding='utf-8'))


def load_documents(raw_index: dict[str, Any]) -> tuple[list[Document], np.ndarray]:
    """Turns a loaded index into Documents and an ``(n, d)`` float32 matrix of their vectors.

    Row ``i`` of the matrix is the embedding of ``documents[i]``. Vectors are stored already
    L2-normalised by the index builder, so they are used as they are.
    """
    items = raw_index.get('items') or []
    documents = [Document.from_item(it) for it in items]
    vectors = [decode_vector(it['vec']) for it in items]
    if not vectors:
        dims = int(raw_index.get('dims') or 0)
        return documents, np.zeros((0, dims), dtype=np.float32)
    dims = {v.shape[0] for v in vectors}
    if len(dims) != 1:
        raise ValueError(f'Knowledge index vectors have different lengths: {sorted(dims)}')
    return documents, np.vstack(vectors).astype(np.float32, copy=False)

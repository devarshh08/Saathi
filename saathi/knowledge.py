"""Searches the knowledge index (built by ``python -m saathi.kb.ingest``) for technique
cards and manual passages that fit what the person is talking about.

A thin compatibility layer over :mod:`saathi.rag`: it loads the index once into a
:class:`~saathi.rag.HybridRetriever` (default 'weighted' strategy: embedding cosine
similarity plus a small BM25 keyword bonus) and keeps the functions and return shapes the
rest of the app uses. The best hits are added, invisibly, to the person's latest message
as reference material (see :class:`~saathi.rag.RAGPipeline`).
"""

from __future__ import annotations

import sys
import unicodedata
from typing import Any

from .config import INDEX_FILE, config
from .rag import (
    DEFAULT_KEYWORD_WEIGHT,
    DEFAULT_THRESHOLDS,
    HybridRetriever,
    NumpyVectorStore,
    RAGPipeline,
    RetrieverConfig,
    read_index,
)
from .rag._js import MISSING as _MISSING
from .rag._js import present as _present
from .rag.augment import card_essentials, reference_note, sources_for
from .rag.sparse import STOP_WORDS as STOP
from .rag.sparse import tokenize

__all__ = [
    'KEYWORD_WEIGHT', 'THRESHOLDS', 'card_essentials', 'get_pipeline', 'get_retriever', 'index_info', 'list_cards',
    'load_index', 'reference_note', 'retrieve', 'search', 'sources_for', 'tokenize', 'STOP',
]

# Tuned against sample messages (see saathi/kb/probe.py). Raise to inject less often.
# Right cards scored 0.37-0.61, small talk under 0.2. Useful passages scored 0.45+.
# The retriever reads this dict at query time, so changing a value here takes effect at once.
# (A copy, so that tuning it never changes the package-wide defaults other retrievers start from.)
THRESHOLDS: dict[str, float] = dict(DEFAULT_THRESHOLDS)
KEYWORD_WEIGHT = DEFAULT_KEYWORD_WEIGHT

# {'items': [index items], 'sources', 'builtAt', 'retriever'} once loaded, else None.
index: dict[str, Any] | None = None
_pipeline = RAGPipeline()


def load_index() -> dict[str, Any] | None:
    """Loads (or reloads) knowledge/index/index.json. Returns None if there is no usable index."""
    global index
    if not INDEX_FILE.exists():
        index = None
        _pipeline.retriever = None
        return None
    raw = read_index(INDEX_FILE)
    if raw.get('embeddingModel') != config.get('embeddingModel'):
        print(
            'Knowledge index was built with a different embedding model. Run `python -m saathi.kb.ingest` again.',
            file=sys.stderr,
        )
        index = None
        _pipeline.retriever = None
        return None
    store = NumpyVectorStore.from_index(raw)
    retriever = HybridRetriever(store, RetrieverConfig(thresholds=THRESHOLDS, keyword_weight=KEYWORD_WEIGHT))
    _ = retriever.bm25  # build the keyword index now rather than on the first message
    index = {
        'items': [d.raw for d in store.documents],
        'sources': raw.get('sources'),
        'builtAt': raw.get('builtAt'),
        'retriever': retriever,
    }
    _pipeline.retriever = retriever
    return index


def get_retriever() -> HybridRetriever | None:
    """The retriever over the loaded index, or None without one."""
    return _pipeline.retriever


def get_pipeline() -> RAGPipeline:
    """The app's RAG pipeline (it finds nothing until an index is loaded)."""
    return _pipeline


def index_info() -> dict[str, Any] | None:
    """Counts for the status screen, or None without an index."""
    if not index:
        return None
    return {
        'builtAt': index['builtAt'],
        'cards': sum(1 for i in index['items'] if i.get('kind') == 'card'),
        'passages': sum(1 for i in index['items'] if i.get('kind') == 'passage'),
        'sources': index['sources'],
    }


async def search(query: str) -> list[dict[str, Any]]:
    """Scores every item for a query. Returns hits ``{'it', 'cos', 'kw', 'score'}``, best first."""
    retriever = get_retriever()
    if retriever is None:
        return []
    return await retriever.search(query)


async def retrieve(query: str) -> dict[str, list[dict[str, Any]]]:
    """Up to two cards (the second only if nearly as good as the first) and at most
    one passage, each above its threshold."""
    return await _pipeline.hits(query)


def _locale_key(s: str) -> tuple:
    """An approximation of JavaScript's localeCompare (ICU root collation).

    Level 1: letters compared without case or accents, with whitespace < punctuation <
    digits < letters. Level 2: accents. Level 3: case, lower case first.
    """

    def rank(c: str) -> int:
        if c.isspace():
            return 0
        if c.isdigit():
            return 2
        if c.isalpha():
            return 3
        return 1

    # Split into base characters, each with the accents (combining marks) that follow it.
    chars: list[tuple[str, str]] = []
    for c in unicodedata.normalize('NFKD', s):
        if unicodedata.combining(c) and chars:
            base, marks = chars[-1]
            chars[-1] = (base, marks + c)
        else:
            chars.append((c, ''))
    primary = tuple((rank(b), b.casefold()) for b, _ in chars)
    secondary = tuple(m for _, m in chars)
    tertiary = tuple(0 if b == b.casefold() else 1 for b, _ in chars)
    return (primary, secondary, tertiary, s)


def list_cards() -> list[dict[str, Any]]:
    """All technique cards for the library screen, sorted by title."""
    if not index:
        return []
    cards = [
        _present(
            {
                'id': i.get('id', _MISSING),
                'title': i.get('title', _MISSING),
                'approach': i['meta'].get('approach', _MISSING),
                'useWhen': i['meta'].get('use_when', _MISSING),
                'basedOn': i['meta'].get('based_on', _MISSING),
                'text': i.get('text', _MISSING),
            }
        )
        for i in index['items']
        if i.get('kind') == 'card'
    ]
    return sorted(cards, key=lambda c: _locale_key(c.get('title', '')))

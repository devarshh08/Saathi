"""Dense embeddings for retrieval, from the local EmbeddingGemma model via Ollama.

EmbeddingGemma is asymmetric: queries and documents get different task prefixes
(``as_query`` / ``as_document`` in :mod:`saathi.embed`) so that a short question lands near
the passages that answer it. Vectors come back L2-normalised (float32), so a dot product is
their cosine similarity. Query vectors are kept in a small LRU cache, since the same message
is often searched more than once (for instance by the probe tool or evaluation).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence

import numpy as np

from .. import embed as _embed

EmbedFn = Callable[[list[str]], Awaitable[list[list[float]]]]


class Embedder:
    """Async embedding of queries and documents, returned as NumPy float32 arrays.

    ``embed_fn`` defaults to :func:`saathi.embed.embed` (looked up at call time); tests can pass
    their own. Requests are sent in batches of ``batch_size`` texts.
    """

    def __init__(self, embed_fn: EmbedFn | None = None, batch_size: int = 16, cache_size: int = 256) -> None:
        if batch_size < 1:
            raise ValueError('batch_size must be at least 1.')
        self._embed_fn = embed_fn
        self.batch_size = batch_size
        self.cache_size = cache_size
        self._cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self.hits = 0
        self.misses = 0

    async def _embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, 0), dtype=np.float32)
        fn = self._embed_fn or _embed.embed
        rows: list[list[float]] = []
        for i in range(0, len(texts), self.batch_size):
            rows.extend(await fn(texts[i : i + self.batch_size]))
        return np.asarray(rows, dtype=np.float32).reshape(len(texts), -1)

    async def embed_documents(self, texts: Sequence[str], titles: Sequence[str | None] | None = None) -> np.ndarray:
        """Embeds documents (with the document prefix); shape ``(len(texts), d)``."""
        if titles is None:
            titles = [None] * len(texts)
        if len(titles) != len(texts):
            raise ValueError('One title (or None) is needed per text.')
        return await self._embed([_embed.as_document(t, title) for t, title in zip(texts, titles)])

    async def embed_queries(self, queries: Sequence[str]) -> np.ndarray:
        """Embeds queries (with the query prefix), using and filling the LRU cache; shape ``(len(queries), d)``."""
        queries = list(queries)
        if not queries:
            return np.zeros((0, 0), dtype=np.float32)
        found: dict[str, np.ndarray] = {}
        for q in dict.fromkeys(queries):  # take cached vectors first: new entries may evict old ones
            if q in self._cache:
                self._cache.move_to_end(q)
                found[q] = self._cache[q]
        missing = [q for q in dict.fromkeys(queries) if q not in found]
        self.hits += len(found)
        self.misses += len(missing)
        if missing:
            fresh = await self._embed([_embed.as_query(q) for q in missing])
            for q, row in zip(missing, fresh):
                vec = row.copy()
                vec.setflags(write=False)
                found[q] = vec
                self._remember(q, vec)
        return np.vstack([found[q] for q in queries])

    async def embed_query(self, query: str) -> np.ndarray:
        """Embeds one query; shape ``(d,)``."""
        return (await self.embed_queries([query]))[0]

    def _remember(self, query: str, vec: np.ndarray) -> None:
        if self.cache_size <= 0:
            return
        self._cache[query] = vec
        self._cache.move_to_end(query)
        while len(self._cache) > self.cache_size:
            self._cache.popitem(last=False)

    def clear_cache(self) -> None:
        self._cache.clear()
        self.hits = self.misses = 0

    def cache_info(self) -> dict[str, int]:
        return {'hits': self.hits, 'misses': self.misses, 'size': len(self._cache), 'maxsize': self.cache_size}

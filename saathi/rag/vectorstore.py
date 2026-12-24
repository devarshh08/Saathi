"""An exact (brute-force) vector store in NumPy.

All document embeddings live in one ``(n, d)`` float32 matrix of L2-normalised rows, so the
cosine similarity of a query with every document is a single matrix-vector product. Top-k
selection uses ``argpartition`` (linear time) before sorting only the k winners. For a few
thousand items this is exact and faster than an approximate index would be.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from .documents import Document, load_documents, read_index


class NumpyVectorStore:
    """Documents plus their unit-length embeddings, searched by cosine similarity.

    Vectors are stored as float32 (as in the index file). Similarities are computed in
    ``compute_dtype`` (float64 by default, from a copy made once) so they agree with a scalar
    double-precision dot product to ~1e-15 and rankings are reproducible.
    """

    def __init__(self, documents: Sequence[Document], vectors: np.ndarray, compute_dtype: Any = np.float64) -> None:
        vectors = np.ascontiguousarray(vectors, dtype=np.float32)
        if vectors.ndim != 2 or vectors.shape[0] != len(documents):
            raise ValueError(f'Expected one vector per document: {len(documents)} documents, vectors of shape {vectors.shape}.')
        self.documents: list[Document] = list(documents)
        self.vectors = vectors
        self.vectors.setflags(write=False)
        self._compute = vectors if np.dtype(compute_dtype) == np.float32 else vectors.astype(compute_dtype)
        self.kinds = np.asarray([d.kind for d in self.documents], dtype=object)
        self._ids = {d.id: i for i, d in enumerate(self.documents)}

    @classmethod
    def from_index(cls, raw_index: dict[str, Any], **kwargs: Any) -> NumpyVectorStore:
        """Builds the store from a loaded ``index.json`` dict."""
        documents, vectors = load_documents(raw_index)
        return cls(documents, vectors, **kwargs)

    @classmethod
    def from_index_file(cls, path: str | Path, **kwargs: Any) -> NumpyVectorStore:
        return cls.from_index(read_index(path), **kwargs)

    def __len__(self) -> int:
        return len(self.documents)

    @property
    def dim(self) -> int:
        return int(self.vectors.shape[1])

    def index_of(self, doc_id: str) -> int:
        return self._ids[doc_id]

    def mask(self, kind: str | None = None) -> np.ndarray:
        """Boolean mask of the documents of one kind (all of them for None)."""
        if kind is None:
            return np.ones(len(self), dtype=bool)
        return self.kinds == kind

    def similarities(self, query: np.ndarray) -> np.ndarray:
        """Cosine similarity of a unit-length query vector with every document; shape ``(n,)``."""
        q = np.asarray(query)
        if len(self) == 0:
            return np.zeros(0, dtype=self._compute.dtype)  # an empty index matches nothing, whatever its stored dims
        if q.shape != (self.dim,):
            raise ValueError(f'Query vector has shape {q.shape}; the index has {self.dim} dimensions.')
        return self._compute @ q.astype(self._compute.dtype, copy=False)

    def top_k(self, query: np.ndarray, k: int, kind: str | None = None) -> list[tuple[int, float]]:
        """The ``k`` most similar documents (optionally of one kind) as ``(index, cosine)``, best first."""
        sims = self.similarities(query)
        candidates = np.flatnonzero(self.mask(kind))
        k = min(k, candidates.size)
        if k <= 0:
            return []
        scores = sims[candidates]
        if k < candidates.size:
            part = np.argpartition(-scores, k - 1)[:k]
            candidates, scores = candidates[part], scores[part]
        order = np.lexsort((candidates, -scores))  # by score, then by index for ties
        return [(int(candidates[i]), float(scores[i])) for i in order]

"""Hybrid retrieval: dense embeddings and sparse keywords, fused, gated and diversified.

Every query is scored against every document by cosine similarity (meaning) and by a lexical
model (BM25 or TF-IDF); a strategy turns those into one ranking. Cards and passages are then
kept only above calibrated relevance thresholds, so small talk retrieves nothing, and passages
can optionally be re-ranked by Maximal Marginal Relevance to avoid near-duplicates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Literal, get_args

import numpy as np

from .embeddings import Embedder
from .fusion import rank_order, reciprocal_rank_fusion, weighted_fusion
from .mmr import mmr_select
from .sparse import BM25, TfidfIndex, tokenize
from .vectorstore import NumpyVectorStore

Strategy = Literal['dense', 'bm25', 'tfidf', 'weighted', 'rrf']
STRATEGIES: tuple[str, ...] = get_args(Strategy)

# Tuned against sample messages (see saathi/kb/probe.py). Raise to inject less often.
# Right cards scored 0.37-0.61, small talk under 0.2. Useful passages scored 0.45+.
DEFAULT_THRESHOLDS: dict[str, float] = {'card': 0.36, 'secondCardWithin': 0.05, 'passage': 0.45}
DEFAULT_KEYWORD_WEIGHT = 0.08

Hit = dict[str, Any]  # {'it': index item, 'cos': float, 'kw': float, 'score': float}
Hits = dict[str, list[Hit]]  # {'cards': [...], 'passages': [...]}


@dataclass
class RetrieverConfig:
    """How :class:`HybridRetriever` ranks and selects.

    strategy:
        ``'weighted'`` (default): cosine + ``keyword_weight`` x max-normalised BM25.
        ``'dense'``: cosine only. ``'bm25'`` / ``'tfidf'``: the lexical score only (a document
        sharing no term with the query is never selected).
        ``'rrf'``: Reciprocal Rank Fusion of the dense and BM25 rankings.
    thresholds:
        Minimum relevance for a card / a passage, and how close a second card must be to the
        first (``secondCardWithin``). They are calibrated for cosine-like scores.
    gate:
        What the thresholds are compared with: ``'score'`` (the strategy's score) or ``'cos'``
        (cosine similarity). Default: ``'score'`` for 'weighted' and 'dense', ``'cos'`` for
        the others, whose scores are on a different scale.
    mmr / mmr_lambda / mmr_candidates:
        Re-rank the passages that pass the threshold by Maximal Marginal Relevance (only matters
        when ``max_passages`` > 1). Relevance is the gate value, so the top-ranked passage is
        still picked first under 'weighted' and 'dense'.
    """

    strategy: Strategy = 'weighted'
    keyword_weight: float = DEFAULT_KEYWORD_WEIGHT
    thresholds: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    gate: Literal['score', 'cos'] | None = None
    max_cards: int = 2
    max_passages: int = 1
    rrf_k: int = 60
    bm25_k1: float = 1.2
    bm25_b: float = 0.75
    tfidf_sublinear: bool = False
    mmr: bool = False
    mmr_lambda: float = 0.7
    mmr_candidates: int = 10

    def __post_init__(self) -> None:
        if self.strategy not in STRATEGIES:
            raise ValueError(f'Unknown strategy {self.strategy!r}; use one of {", ".join(STRATEGIES)}.')
        if self.gate not in (None, 'score', 'cos'):
            raise ValueError("gate must be 'score', 'cos' or None.")
        if not 0.0 <= self.mmr_lambda <= 1.0:
            raise ValueError('mmr_lambda must be between 0 and 1.')

    @property
    def gate_on(self) -> Literal['score', 'cos']:
        if self.gate is not None:
            return self.gate
        return 'score' if self.strategy in ('weighted', 'dense') else 'cos'


@dataclass(frozen=True)
class Scores:
    """Per-document scores for one query (arrays of shape ``(n,)``)."""

    cos: np.ndarray  # cosine similarity
    kw: np.ndarray  # lexical score (BM25, or TF-IDF cosine for the 'tfidf' strategy)
    score: np.ndarray  # the strategy's final score


class HybridRetriever:
    """Searches a :class:`NumpyVectorStore` with dense, sparse or fused scoring.

    ``search``/``retrieve`` embed the query and return the hit shape the app has always used:
    ``{'it': item, 'cos', 'kw', 'score'}``. ``rank``/``select`` take a precomputed query vector.
    """

    def __init__(self, store: NumpyVectorStore, config: RetrieverConfig | None = None, embedder: Embedder | None = None) -> None:
        self.store = store
        self.config = config or RetrieverConfig()
        self.embedder = embedder or Embedder()

    @cached_property
    def _tokens(self) -> list[list[str]]:
        return [tokenize(d.keyword_text()) for d in self.store.documents]

    @cached_property
    def bm25(self) -> BM25:
        return BM25(self._tokens, k1=self.config.bm25_k1, b=self.config.bm25_b)

    @cached_property
    def tfidf(self) -> TfidfIndex:
        return TfidfIndex(self._tokens, sublinear_tf=self.config.tfidf_sublinear)

    # ---------- scoring ----------
    def score(self, query_vec: np.ndarray, query: str) -> Scores:
        """Scores every document for a query under the configured strategy."""
        cfg = self.config
        cos = self.store.similarities(query_vec)
        kw = self.tfidf.scores(query) if cfg.strategy == 'tfidf' else self.bm25.scores(query)
        if cfg.strategy == 'weighted':
            score = weighted_fusion(cos, kw, cfg.keyword_weight)
        elif cfg.strategy == 'dense':
            score = cos
        elif cfg.strategy in ('bm25', 'tfidf'):
            score = kw
        else:  # rrf: a document BM25 doesn't match at all is left out of its ranking
            score = reciprocal_rank_fusion([rank_order(cos), rank_order(kw, min_score=0.0)], len(self.store), k=cfg.rrf_k)
        return Scores(cos=cos, kw=kw, score=score)

    def _hit(self, s: Scores, i: int) -> Hit:
        return {'it': self.store.documents[i].raw, 'cos': float(s.cos[i]), 'kw': float(s.kw[i]), 'score': float(s.score[i])}

    def rank(self, query_vec: np.ndarray, query: str, limit: int | None = None) -> list[Hit]:
        """All documents (or the first ``limit``), best first; ties keep index order."""
        s = self.score(query_vec, query)
        order = rank_order(s.score)
        if limit is not None:
            order = order[:limit]
        return [self._hit(s, int(i)) for i in order]

    def select(self, query_vec: np.ndarray, query: str) -> Hits:
        """Cards and passages above their thresholds.

        The best card is kept, plus up to ``max_cards - 1`` more whose gate value is within
        ``secondCardWithin`` of the best; then up to ``max_passages`` passages (MMR-ordered if
        enabled).
        """
        cfg, thr = self.config, self.config.thresholds
        s = self.score(query_vec, query)
        gate = s.cos if cfg.gate_on == 'cos' else s.score
        # A purely lexical model retrieves only documents that share a term with the query; a zero
        # score is "no match", not a rank (otherwise ties at zero would come back in index order).
        order = rank_order(s.score, min_score=0.0 if cfg.strategy in ('bm25', 'tfidf') else None)

        card_ids = order[(self.store.kinds[order] == 'card') & (gate[order] >= thr['card'])]
        cards = [
            int(i)
            for n, i in enumerate(card_ids[: cfg.max_cards])
            if n == 0 or gate[card_ids[0]] - gate[i] <= thr['secondCardWithin']
        ]

        passage_ids = order[(self.store.kinds[order] == 'passage') & (gate[order] >= thr['passage'])]
        if cfg.mmr and passage_ids.size > 1 and cfg.max_passages > 1:
            pool = passage_ids[: cfg.mmr_candidates]
            # Relevance is the gate value (the strategy's own score when that is cosine-scaled, so
            # MMR's first pick is the top-ranked passage; cosine for the rank-based strategies), on
            # the same scale as the document-document cosine similarities it is traded against.
            picked = mmr_select(gate[pool], self.store.vectors[pool], cfg.max_passages, cfg.mmr_lambda)
            passages = [int(pool[p]) for p in picked]
        else:
            passages = [int(i) for i in passage_ids[: cfg.max_passages]]

        return {'cards': [self._hit(s, i) for i in cards], 'passages': [self._hit(s, i) for i in passages]}

    # ---------- with embedding ----------
    async def search(self, query: str, limit: int | None = None) -> list[Hit]:
        """Embeds the query and ranks every document (see :meth:`rank`)."""
        return self.rank(await self.embedder.embed_query(query), query, limit)

    async def retrieve(self, query: str) -> Hits:
        """Embeds the query and selects cards and passages (see :meth:`select`)."""
        return self.select(await self.embedder.embed_query(query), query)

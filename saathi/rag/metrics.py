"""Ranking metrics for evaluating retrieval.

Each function takes a ranked list of document ids (best first) and the ground truth for one
query: a set of relevant ids, or for the graded metrics a mapping of id -> relevance grade
(a set means grade 1 for each member). Averaging over queries gives the usual mean metrics,
e.g. MRR is the mean of :func:`reciprocal_rank`.

Conventions: a document listed more than once in ``ranked`` counts only at its first position;
its repeats take up their positions but earn nothing (so no metric can exceed 1), and ``k`` beyond the end of ``ranked`` counts the missing positions
as not relevant. A query with no relevant documents (an off-topic query) scores 0 on recall,
hit rate, RR and nDCG by convention (trec_eval instead skips such queries): to match that,
leave them out of the averages and judge them by whether anything was retrieved at all.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence

Relevance = Collection[Hashable] | Mapping[Hashable, float]


def _grades(relevant: Relevance) -> Mapping[Hashable, float]:
    if isinstance(relevant, Mapping):
        if any(g < 0 for g in relevant.values()):
            raise ValueError('Relevance grades must be non-negative.')
        return relevant
    return {doc: 1.0 for doc in relevant}


def _relevant_set(relevant: Relevance) -> set[Hashable]:
    return {d for d, g in _grades(relevant).items() if g > 0}


def _dedupe(ranked: Sequence[Hashable]) -> list[Hashable]:
    """The ranking with every repeat of a document replaced by a placeholder that matches nothing.

    The repeat keeps its slot (it still uses up a position in the top k) but earns no credit.
    """
    seen: set[Hashable] = set()
    out: list[Hashable] = []
    for d in ranked:
        out.append(object() if d in seen else d)
        seen.add(d)
    return out


def _check_k(k: int) -> None:
    if k < 1:
        raise ValueError('k must be at least 1.')


def precision_at_k(ranked: Sequence[Hashable], relevant: Relevance, k: int) -> float:
    """P@k = |relevant in top k| / k (missing positions count as not relevant)."""
    _check_k(k)
    rel = _relevant_set(relevant)
    return sum(1 for d in _dedupe(ranked)[:k] if d in rel) / k


def recall_at_k(ranked: Sequence[Hashable], relevant: Relevance, k: int) -> float:
    """R@k = |relevant in top k| / |relevant| (0 when nothing is relevant)."""
    _check_k(k)
    rel = _relevant_set(relevant)
    if not rel:
        return 0.0
    return sum(1 for d in _dedupe(ranked)[:k] if d in rel) / len(rel)


def hit_rate_at_k(ranked: Sequence[Hashable], relevant: Relevance, k: int) -> float:
    """HR@k = 1 if any relevant document is in the top k, else 0."""
    _check_k(k)
    rel = _relevant_set(relevant)
    return 1.0 if any(d in rel for d in _dedupe(ranked)[:k]) else 0.0


def reciprocal_rank(ranked: Sequence[Hashable], relevant: Relevance) -> float:
    """RR = 1 / rank of the first relevant document (rank starting at 1), or 0 if there is none."""
    rel = _relevant_set(relevant)
    for i, d in enumerate(_dedupe(ranked), start=1):
        if d in rel:
            return 1.0 / i
    return 0.0


def mean_reciprocal_rank(runs: Iterable[tuple[Sequence[Hashable], Relevance]]) -> float:
    """MRR = (1/|Q|) * sum over queries of RR, for ``(ranked, relevant)`` pairs."""
    rrs = [reciprocal_rank(ranked, relevant) for ranked, relevant in runs]
    return sum(rrs) / len(rrs) if rrs else 0.0


def _gain(grade: float, exponential: bool) -> float:
    return 2.0**grade - 1.0 if exponential else grade


def dcg_at_k(ranked: Sequence[Hashable], relevant: Relevance, k: int, exponential: bool = False) -> float:
    """DCG@k = sum_{i=1..k} gain(rel_i) / log2(i + 1).

    ``gain(rel) = rel`` (Jarvelin & Kekalainen), or ``2^rel - 1`` with ``exponential=True``
    (Burges et al.), which stresses highly relevant documents.
    """
    _check_k(k)
    grades = _grades(relevant)
    return sum(_gain(grades.get(d, 0.0), exponential) / math.log2(i + 1) for i, d in enumerate(_dedupe(ranked)[:k], start=1))


def ndcg_at_k(ranked: Sequence[Hashable], relevant: Relevance, k: int, exponential: bool = False) -> float:
    """nDCG@k = DCG@k / IDCG@k, where IDCG@k is the DCG of the ideal ordering (0 if IDCG is 0)."""
    _check_k(k)
    grades = _grades(relevant)
    ideal = sorted((g for g in grades.values() if g > 0), reverse=True)[:k]
    idcg = sum(_gain(g, exponential) / math.log2(i + 1) for i, g in enumerate(ideal, start=1))
    if idcg == 0:
        return 0.0
    return dcg_at_k(ranked, grades, k, exponential) / idcg

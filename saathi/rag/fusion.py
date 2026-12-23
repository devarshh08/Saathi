"""Combining dense (embedding) and sparse (keyword) retrieval scores.

*Weighted score fusion* adds a small, max-normalised keyword score to the cosine similarity,
so exact word matches break near-ties without overpowering meaning; this is Saathi's default.
*Reciprocal Rank Fusion* (Cormack, Clarke & Buettcher, 2009) ignores score scales entirely and
sums ``1 / (k + rank)`` over the rankings, which makes it robust when scores aren't comparable.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np


def max_normalise(scores: np.ndarray, floor: float = 1e-6) -> np.ndarray:
    """``s / max(floor, max(s))``: scales the best score to 1 (the floor avoids dividing by zero)."""
    if scores.size == 0:
        return scores.astype(np.float64)
    return scores / max(floor, float(scores.max()))


def weighted_fusion(dense: np.ndarray, sparse: np.ndarray, weight: float = 0.08, floor: float = 1e-6) -> np.ndarray:
    """Weighted score fusion.

    .. math:: \\mathrm{score}(d) = \\cos(q, d) + w \\cdot \\frac{s(d)}{\\max(\\epsilon, \\max_{d'} s(d'))}

    with ``s`` the sparse (BM25) score, ``w = weight`` and ``epsilon = floor``.
    """
    return dense + weight * max_normalise(sparse, floor)


def rank_order(scores: np.ndarray, min_score: float | None = None) -> np.ndarray:
    """Document indices sorted best first (ties keep index order).

    With ``min_score``, documents scoring at or below it are left out (for sparse models, whose
    zero scores mean "no matching term" rather than a rank).
    """
    order = np.argsort(-scores, kind='stable')
    if min_score is not None:
        order = order[scores[order] > min_score]
    return order


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[int] | np.ndarray], n: int, k: int = 60, weights: Sequence[float] | None = None
) -> np.ndarray:
    """Reciprocal Rank Fusion over several rankings of ``n`` documents.

    .. math:: \\mathrm{RRF}(d) = \\sum_{r} \\frac{w_r}{k + \\mathrm{rank}_r(d)}

    ``rankings`` are lists of document indices, best first; ranks start at 1 and are list
    positions, so documents a ranking scored equally get consecutive ranks in the order given
    (:func:`rank_order` lists ties by index). A document a ranking leaves out gets nothing from
    it. Each ranking must name a document at most once, with an index in ``[0, n)``. Returns
    the fused score of every document.
    """
    if weights is None:
        weights = [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError('One weight is needed per ranking.')
    if k < 0:
        raise ValueError('k must be non-negative.')
    fused = np.zeros(n, dtype=np.float64)
    for ranking, w in zip(rankings, weights):
        ids = np.asarray(ranking, dtype=np.int64).reshape(-1)
        if ids.size and (ids.min() < 0 or ids.max() >= n):
            raise ValueError(f'Ranking holds a document index outside [0, {n}).')
        if np.unique(ids).size != ids.size:
            # Fancy-index += would silently count a repeated document only once.
            raise ValueError('A ranking lists the same document more than once.')
        fused[ids] += w / (k + np.arange(1, ids.size + 1, dtype=np.float64))
    return fused

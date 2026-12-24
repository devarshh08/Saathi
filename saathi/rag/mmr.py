"""Maximal Marginal Relevance (Carbonell & Goldstein, 1998).

MMR picks results one at a time, each time taking the candidate that is most relevant to the
query while least similar to what has already been picked. The trade-off ``lambda`` runs from
pure relevance (1.0) to pure diversity (0.0), so near-duplicate passages (such as overlapping
chunks of the same page) don't crowd out other useful material.
"""

from __future__ import annotations

import numpy as np


def mmr_select(query_similarity: np.ndarray, candidates: np.ndarray, k: int, lambda_: float = 0.7) -> list[int]:
    """Selects up to ``k`` candidates by Maximal Marginal Relevance.

    .. math::

        \\mathrm{MMR} = \\arg\\max_{d_i \\in C \\setminus S}
            \\Big[\\lambda\\,\\mathrm{sim}(d_i, q) - (1 - \\lambda) \\max_{d_j \\in S} \\mathrm{sim}(d_i, d_j)\\Big]

    ``query_similarity`` is ``sim(d_i, q)`` for each candidate, shape ``(m,)``; ``candidates``
    are the candidates' L2-normalised vectors, shape ``(m, d)``, so ``sim(d_i, d_j)`` is their
    dot product. Returns positions into the candidates in the order picked (ties go to the
    earlier candidate).
    """
    m = query_similarity.shape[0]
    if candidates.shape[0] != m:
        raise ValueError('query_similarity and candidates must have the same length.')
    k = min(k, m)
    if k <= 0:
        return []
    vecs = candidates.astype(np.float64, copy=False)
    pairwise = vecs @ vecs.T
    relevance = query_similarity.astype(np.float64, copy=False)
    redundancy = np.full(m, -np.inf)  # max similarity to anything selected so far
    available = np.ones(m, dtype=bool)
    picked: list[int] = []
    for _ in range(k):
        if not picked:
            # S is empty, so there is no redundancy term: the most relevant candidate goes first
            # (also for lambda = 0, where the objective alone would tie every candidate at 0).
            i = int(np.argmax(relevance))
        else:
            mmr = lambda_ * relevance - (1 - lambda_) * redundancy
            mmr[~available] = -np.inf
            i = int(np.argmax(mmr))
        picked.append(i)
        available[i] = False
        redundancy = np.maximum(redundancy, pairwise[i])
    return picked

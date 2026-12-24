"""Sparse (lexical) retrieval: Okapi BM25 and TF-IDF with cosine similarity.

Both models score documents by the query terms they contain. The corpus is held as an
inverted index in compressed sparse column form (for each vocabulary term, the documents that
contain it and how often), so a query touches only the postings of its own terms and each
term's contribution is added to all its documents in one vectorised NumPy operation.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence

import numpy as np

STOP_WORDS: frozenset[str] = frozenset(
    'a an and are as at be but by for from has have he her his i if in is it its me my of on or our she so that the their them they this to was we were what when which who will with you your not do does did just very really can could would should about into than then there these those been being am im ive dont cant feel feeling like get got'.split(
        ' '
    )
)

_WORD = re.compile(r"[a-z][a-z'-]+")

Tokenizer = Callable[[str], list[str]]


def tokenize(text: str) -> list[str]:
    """Lower-case words of three or more letters, without stop words."""
    return [w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in STOP_WORDS]


class InvertedIndex:
    """Term -> postings (document ids and term frequencies), stored as CSC arrays.

    For term ``j``, ``doc_ids[indptr[j]:indptr[j+1]]`` are the documents containing it (in
    ascending order) and ``tf[...]`` the matching term frequencies.
    """

    def __init__(self, corpus: Sequence[Sequence[str]]) -> None:
        self.n_docs = len(corpus)
        self.vocabulary: dict[str, int] = {}
        cols: list[int] = []
        rows: list[int] = []
        counts: list[int] = []
        for d, tokens in enumerate(corpus):
            for term, f in Counter(tokens).items():
                cols.append(self.vocabulary.setdefault(term, len(self.vocabulary)))
                rows.append(d)
                counts.append(f)
        col = np.asarray(cols, dtype=np.int64)
        order = np.argsort(col, kind='stable')  # group by term, documents stay ascending
        self.doc_ids = np.asarray(rows, dtype=np.int64)[order]
        self.tf = np.asarray(counts, dtype=np.float64)[order]
        self.indptr = np.zeros(len(self.vocabulary) + 1, dtype=np.int64)
        np.cumsum(np.bincount(col, minlength=len(self.vocabulary)), out=self.indptr[1:])
        #: Document frequency of every term (number of documents containing it).
        self.df = np.diff(self.indptr)
        #: Length of every document in tokens.
        self.doc_len = np.asarray([len(t) for t in corpus], dtype=np.int64)

    def postings(self, term: str) -> tuple[np.ndarray, np.ndarray] | None:
        """(document ids, term frequencies) for a term, or None if it is not in the vocabulary."""
        j = self.vocabulary.get(term)
        if j is None:
            return None
        lo, hi = self.indptr[j], self.indptr[j + 1]
        return self.doc_ids[lo:hi], self.tf[lo:hi]

    def document_frequency(self, term: str) -> int:
        j = self.vocabulary.get(term)
        return 0 if j is None else int(self.df[j])


def _terms(query: str | Iterable[str], tokenizer: Tokenizer) -> list[str]:
    return tokenizer(query) if isinstance(query, str) else list(query)


class BM25:
    """Okapi BM25.

    .. math::

        \\mathrm{score}(q, d) = \\sum_{t \\in q} \\mathrm{idf}(t)\\,
            \\frac{f_{t,d}\\,(k_1 + 1)}{f_{t,d} + k_1\\,(1 - b + b\\,|d| / \\mathrm{avgdl})},
        \\qquad \\mathrm{idf}(t) = \\ln\\Big(1 + \\frac{N - n_t + 0.5}{n_t + 0.5}\\Big)

    where ``f_{t,d}`` is the frequency of term ``t`` in document ``d``, ``|d|`` the document
    length, ``avgdl`` the mean length, ``N`` the number of documents and ``n_t`` the number
    containing ``t`` (the always-positive Lucene idf). Each distinct query term counts once.
    With the defaults (``k1 = 1.2``, ``b = 0.75`` and :func:`tokenize`) scores equal those of
    the original knowledge search exactly.
    """

    def __init__(
        self, corpus: Sequence[Sequence[str]], k1: float = 1.2, b: float = 0.75, tokenizer: Tokenizer = tokenize
    ) -> None:
        self.k1 = k1
        self.b = b
        self.tokenizer = tokenizer
        self.index = InvertedIndex(corpus)
        n = self.index.n_docs
        self.avgdl = int(self.index.doc_len.sum()) / (n or 1)
        # Per-document length normalisation k1 * (1 - b + b * |d| / avgdl), computed once.
        self._norm = k1 * ((1 - b) + b * (self.index.doc_len / (self.avgdl or 1.0)))

    @classmethod
    def from_texts(cls, texts: Iterable[str], k1: float = 1.2, b: float = 0.75, tokenizer: Tokenizer = tokenize) -> BM25:
        return cls([tokenizer(t) for t in texts], k1=k1, b=b, tokenizer=tokenizer)

    def __len__(self) -> int:
        return self.index.n_docs

    def idf(self, term: str) -> float:
        """ln(1 + (N - n_t + 0.5) / (n_t + 0.5))."""
        n, df = self.index.n_docs, self.index.document_frequency(term)
        return math.log(1 + (n - df + 0.5) / (df + 0.5))

    def scores(self, query: str | Iterable[str]) -> np.ndarray:
        """BM25 score of every document for the query (text or tokens); shape ``(N,)``."""
        out = np.zeros(self.index.n_docs, dtype=np.float64)
        for term in dict.fromkeys(_terms(query, self.tokenizer)):  # distinct terms, in order
            posting = self.index.postings(term)
            if posting is None:
                continue
            docs, f = posting
            out[docs] += (self.idf(term) * f * (self.k1 + 1)) / (f + self._norm[docs])
        return out


class TfidfIndex:
    """TF-IDF vectors compared by cosine similarity.

    .. math::

        w_{t,d} = \\mathrm{tf}(t, d)\\,\\mathrm{idf}(t), \\qquad
        \\mathrm{idf}(t) = \\ln\\frac{1 + N}{1 + n_t} + 1 \\ \\text{(smooth)} \\quad\\text{or}\\quad
        \\ln\\frac{N}{n_t} + 1,

        \\mathrm{sim}(q, d) = \\frac{\\sum_t w_{t,q}\\,w_{t,d}}{\\lVert w_q \\rVert\\,\\lVert w_d \\rVert}

    with ``tf`` the raw count, or ``1 + ln(count)`` when ``sublinear_tf`` is set. The query is
    weighted the same way as the documents.
    """

    def __init__(
        self,
        corpus: Sequence[Sequence[str]],
        smooth_idf: bool = True,
        sublinear_tf: bool = False,
        tokenizer: Tokenizer = tokenize,
    ) -> None:
        self.smooth_idf = smooth_idf
        self.sublinear_tf = sublinear_tf
        self.tokenizer = tokenizer
        self.index = InvertedIndex(corpus)
        n, df = self.index.n_docs, self.index.df.astype(np.float64)
        self.idf_ = np.log((1 + n) / (1 + df)) + 1 if smooth_idf else np.log(n / df) + 1
        # Weight of every posting, and each document's vector norm.
        term_of_posting = np.repeat(np.arange(len(self.index.vocabulary)), self.index.df)
        self._weights = self._tf(self.index.tf) * self.idf_[term_of_posting]
        sq = np.zeros(n, dtype=np.float64)
        np.add.at(sq, self.index.doc_ids, self._weights**2)
        self.doc_norms = np.sqrt(sq)

    @classmethod
    def from_texts(
        cls, texts: Iterable[str], smooth_idf: bool = True, sublinear_tf: bool = False, tokenizer: Tokenizer = tokenize
    ) -> TfidfIndex:
        return cls([tokenizer(t) for t in texts], smooth_idf=smooth_idf, sublinear_tf=sublinear_tf, tokenizer=tokenizer)

    def __len__(self) -> int:
        return self.index.n_docs

    def _tf(self, counts: np.ndarray) -> np.ndarray:
        return 1 + np.log(counts) if self.sublinear_tf else counts

    def scores(self, query: str | Iterable[str]) -> np.ndarray:
        """Cosine similarity between the query's TF-IDF vector and every document's; shape ``(N,)``."""
        dot = np.zeros(self.index.n_docs, dtype=np.float64)
        q_sq = 0.0
        for term, count in Counter(_terms(query, self.tokenizer)).items():
            j = self.index.vocabulary.get(term)
            if j is None:
                continue  # weight zero: the term is in no document
            q_w = float(self._tf(np.float64(count)) * self.idf_[j])
            q_sq += q_w * q_w
            lo, hi = self.index.indptr[j], self.index.indptr[j + 1]
            dot[self.index.doc_ids[lo:hi]] += q_w * self._weights[lo:hi]
        if q_sq == 0.0:
            return dot
        denom = math.sqrt(q_sq) * self.doc_norms
        return np.divide(dot, denom, out=np.zeros_like(dot), where=denom > 0)

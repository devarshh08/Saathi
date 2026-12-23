"""Benchmark of card retrieval on the labelled queries in ``eval/retrieval.json``.

    python -m saathi.rag.evaluate                 (needs Ollama with the embedding model)
    python -m saathi.rag.evaluate --no-write      print the tables only

Every query is embedded once (one batched pass through :class:`~saathi.rag.Embedder`) and the
same vector is then scored under each strategy, so the strategies differ only in how they rank
and select. Two things are measured, on the exercise cards only (passages are not labelled):

1. **Ranking quality** of the card ranking (all 23 cards, best first), averaged over the
   on-topic queries, overall and per language:

   - HR@1: is the top card relevant (grade >= 1)?
   - R@3: the share of the relevant cards found in the top 3.
   - MRR: mean of 1 / rank of the first relevant card.
   - nDCG@3: graded (grade 2 = best card, 1 = also useful), linear gain, log2(i + 1) discount.

   For the purely lexical strategies ('bm25', 'tfidf') a card that shares no term with the
   query is not ranked at all (as in :meth:`HybridRetriever.select`), rather than being
   listed in index order among the zero scores.

2. **Threshold behaviour** of the full selection step (:meth:`HybridRetriever.select`) with
   the default thresholds: what the app would actually inject.

   - card precision: correct cards / cards returned, over all queries (any card returned for
     an off-topic query is wrong).
   - coverage: share of on-topic queries that get at least one relevant card.
   - false triggers: share of off-topic queries that get any card (also given for the
     off-topic queries of 4+ words, the only ones the app searches at all).

   The card threshold of 'weighted' is then swept from 0.30 to 0.45 and the best trade-off
   picked by Youden's J = coverage - false-trigger rate (ties: higher precision, then the
   threshold nearest the current one).

Differences between each strategy and 'weighted' are given with a paired bootstrap 95%
confidence interval over the on-topic queries (resampling queries with replacement), since
64 queries is a small sample. Results go to ``eval/results/<YYYY-MM-DD-HH-MM>_retrieval/``
as ``results.json`` and ``report.md``. Nothing here changes the app's defaults.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from ..config import INDEX_FILE, ROOT, config
from .documents import read_index
from .embeddings import Embedder
from .fusion import rank_order
from .metrics import hit_rate_at_k, ndcg_at_k, recall_at_k, reciprocal_rank
from .query import MIN_WORDS, word_count
from .retriever import DEFAULT_THRESHOLDS, STRATEGIES, HybridRetriever, RetrieverConfig
from .vectorstore import NumpyVectorStore

QUERIES_FILE = ROOT / 'eval' / 'retrieval.json'
RESULTS_DIR = ROOT / 'eval' / 'results'
BASELINE = 'weighted'  # the app's current default strategy
LANGUAGES = {'en': 'English', 'hinglish': 'Hinglish', 'hi': 'Hindi'}
RANK_METRICS = ('hr@1', 'r@3', 'mrr', 'ndcg@3')
SWEEP = [round(t, 2) for t in np.arange(30, 46) / 100]  # 0.30, 0.31, ..., 0.45
# 'dense' has no keyword bonus (up to +0.08 under 'weighted'), so its useful range starts lower.
DENSE_SWEEP = [round(t, 2) for t in np.arange(20, 46) / 100]  # 0.20, ..., 0.45
BOOTSTRAP_SAMPLES = 10_000
LEXICAL = ('bm25', 'tfidf')
CARD_PREFIX = 'card:'  # index ids are 'card:<file stem>'; the labels use the bare file stem


def card_name(doc_id: str) -> str:
    """The label id (file stem) of a card's index id."""
    return doc_id.removeprefix(CARD_PREFIX)


@dataclass(frozen=True)
class Query:
    id: str
    text: str
    language: str
    positive: bool
    relevant: tuple[str, ...]  # card ids, best first
    grades: Mapping[str, float] = field(default_factory=dict)

    @property
    def searched_in_app(self) -> bool:
        """Whether the app would search this message at all (it skips messages under 4 words)."""
        return word_count(self.text) >= MIN_WORDS


def load_queries(path: Path = QUERIES_FILE) -> list[Query]:
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    return [
        Query(
            id=q['id'],
            text=q['text'],
            language=q['language'],
            positive=q['kind'] == 'on-topic',
            relevant=tuple(q['relevant']),
            grades={k: float(v) for k, v in q.get('grades', {}).items()},
        )
        for q in data['queries']
    ]


# ---------- ranking quality ----------
def card_ranking(retriever: HybridRetriever, qvec: np.ndarray, text: str) -> list[str]:
    """Card ids, best first, under the retriever's strategy (zero lexical scores left out)."""
    s = retriever.score(qvec, text).score
    order = rank_order(s, min_score=0.0 if retriever.config.strategy in LEXICAL else None)
    store = retriever.store
    return [card_name(store.documents[i].id) for i in order if store.kinds[i] == 'card']


def rank_metrics(ranked: Sequence[str], q: Query) -> dict[str, float]:
    return {
        'hr@1': hit_rate_at_k(ranked, q.relevant, 1),
        'r@3': recall_at_k(ranked, q.relevant, 3),
        'mrr': reciprocal_rank(ranked, q.relevant),
        'ndcg@3': ndcg_at_k(ranked, q.grades, 3),
    }


def mean_metrics(rows: Sequence[Mapping[str, float]]) -> dict[str, float]:
    return {m: float(np.mean([r[m] for r in rows])) if rows else float('nan') for m in RANK_METRICS}


def paired_bootstrap(a: np.ndarray, b: np.ndarray, samples: int = BOOTSTRAP_SAMPLES, seed: int = 0) -> dict[str, float]:
    """Mean of ``a - b`` with a percentile 95% CI from resampling the paired queries.

    .. math:: \\Delta^{*}_j = \\frac{1}{n} \\sum_{i \\in S_j} (a_i - b_i),\\quad S_j \\sim \\mathrm{Uniform}\\{1..n\\}^n

    The interval is the 2.5th to 97.5th percentile of the resampled means (Efron & Tibshirani).
    """
    d = np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64)
    rng = np.random.default_rng(seed)
    means = d[rng.integers(0, d.size, size=(samples, d.size))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {'diff': float(d.mean()), 'ci95': [float(lo), float(hi)], 'wins': int((d > 0).sum()), 'losses': int((d < 0).sum())}


# ---------- threshold behaviour ----------
def selected_cards(retriever: HybridRetriever, qvec: np.ndarray, text: str) -> list[str]:
    return [card_name(h['it']['id']) for h in retriever.select(qvec, text)['cards']]


def threshold_metrics(selected: Mapping[str, Sequence[str]], queries: Sequence[Query]) -> dict[str, Any]:
    """What a selection rule returns, judged against the labels (see the module docstring)."""
    pos = [q for q in queries if q.positive]
    neg = [q for q in queries if not q.positive]
    neg4 = [q for q in neg if q.searched_in_app]
    returned = sum(len(selected[q.id]) for q in queries)
    correct = sum(1 for q in pos for c in selected[q.id] if c in q.relevant)

    def share(qs: Sequence[Query], pred: Callable[[Query], bool]) -> float:
        return sum(1 for q in qs if pred(q)) / len(qs) if qs else float('nan')

    coverage = share(pos, lambda q: any(c in q.relevant for c in selected[q.id]))
    false_trigger = share(neg, lambda q: bool(selected[q.id]))
    return {
        'cards_returned': returned,
        'cards_correct': correct,
        'precision': correct / returned if returned else float('nan'),
        'coverage': coverage,
        'best_card_first': share(pos, lambda q: bool(selected[q.id]) and selected[q.id][0] == q.relevant[0]),
        'silent_on_topic': share(pos, lambda q: not selected[q.id]),
        'false_trigger': false_trigger,
        'false_trigger_4plus': share(neg4, lambda q: bool(selected[q.id])),
        'n_off_topic_4plus': len(neg4),
        'cards_per_on_topic': sum(len(selected[q.id]) for q in pos) / len(pos) if pos else float('nan'),
        'youden_j': coverage - false_trigger,
        'coverage_by_language': {
            lang: share([q for q in pos if q.language == lang], lambda q: any(c in q.relevant for c in selected[q.id]))
            for lang in LANGUAGES
        },
    }


def best_tradeoff(sweep: Sequence[Mapping[str, Any]], current: float) -> Mapping[str, Any]:
    """The sweep row with the highest Youden's J; ties go to higher precision, then the threshold nearest ``current``."""
    return max(sweep, key=lambda r: (round(r['youden_j'], 9), round(r['precision'], 9), -abs(r['card'] - current)))


def sweep_card_threshold(
    store: NumpyVectorStore, embedder: Embedder, strategy: str, values: Sequence[float],
    queries: Sequence[Query], qvec: Mapping[str, np.ndarray],
) -> list[dict[str, Any]]:
    """Threshold metrics for each card threshold in ``values`` (other thresholds at their defaults)."""
    rows = []
    for t in values:
        cfg = RetrieverConfig(strategy=strategy, thresholds={**DEFAULT_THRESHOLDS, 'card': float(t)})  # type: ignore[arg-type]
        r = HybridRetriever(store, cfg, embedder)
        sel = {q.id: selected_cards(r, qvec[q.id], q.text) for q in queries}
        rows.append({'card': float(t), **threshold_metrics(sel, queries)})
    return rows


# ---------- the run ----------
async def run(queries_path: Path = QUERIES_FILE, index_path: Path = INDEX_FILE) -> dict[str, Any]:
    raw = read_index(index_path)
    if raw.get('embeddingModel') != config.get('embeddingModel'):
        raise SystemExit('The knowledge index was built with a different embedding model. Run `python -m saathi.kb.ingest` again.')
    store = NumpyVectorStore.from_index(raw)
    queries = load_queries(queries_path)
    card_ids = {card_name(d.id) for d in store.documents if d.kind == 'card'}
    unknown = sorted({c for q in queries for c in q.relevant} - card_ids)
    if unknown:
        raise SystemExit(f'Labelled card ids missing from the index: {", ".join(unknown)}')

    embedder = Embedder(batch_size=16)
    vecs = await embedder.embed_queries([q.text for q in queries])  # each query embedded once
    qvec = {q.id: vecs[i] for i, q in enumerate(queries)}
    pos = [q for q in queries if q.positive]

    retrievers = {s: HybridRetriever(store, RetrieverConfig(strategy=s), embedder) for s in STRATEGIES}

    # 1. Ranking quality.
    per_query: dict[str, dict[str, Any]] = {q.id: {'language': q.language, 'positive': q.positive} for q in queries}
    ranking: dict[str, Any] = {}
    for s, r in retrievers.items():
        rows = {}
        for q in pos:
            ranked = card_ranking(r, qvec[q.id], q.text)
            rows[q.id] = rank_metrics(ranked, q)
            per_query[q.id].setdefault('top3', {})[s] = ranked[:3]
            per_query[q.id].setdefault('rank_of_best', {})[s] = ranked.index(q.relevant[0]) + 1 if q.relevant[0] in ranked else None
        ranking[s] = {
            'overall': {'n': len(pos), **mean_metrics(list(rows.values()))},
            'by_language': {
                lang: {'n': sum(1 for q in pos if q.language == lang), **mean_metrics([rows[q.id] for q in pos if q.language == lang])}
                for lang in LANGUAGES
            },
            'per_query': rows,
        }
    comparisons = {
        s: {
            m: paired_bootstrap(
                np.array([ranking[s]['per_query'][q.id][m] for q in pos]),
                np.array([ranking[BASELINE]['per_query'][q.id][m] for q in pos]),
            )
            for m in RANK_METRICS
        }
        for s in STRATEGIES
        if s != BASELINE
    }

    # 2. Threshold behaviour with the default thresholds.
    thresholds: dict[str, Any] = {}
    for s, r in retrievers.items():
        sel = {q.id: selected_cards(r, qvec[q.id], q.text) for q in queries}
        for q in queries:
            per_query[q.id].setdefault('selected', {})[s] = sel[q.id]
        thresholds[s] = {'gate': r.config.gate_on, **threshold_metrics(sel, queries)}

    # 3. Card-threshold sweep for 'weighted' (and, for a like-for-like comparison, 'dense').
    current = DEFAULT_THRESHOLDS['card']
    sweep = sweep_card_threshold(store, embedder, BASELINE, SWEEP, queries, qvec)
    best = best_tradeoff(sweep, current)
    dense_sweep = sweep_card_threshold(store, embedder, 'dense', DENSE_SWEEP, queries, qvec)
    dense_best = best_tradeoff(dense_sweep, current)

    # Score distributions behind the thresholds ('weighted').
    w = retrievers[BASELINE]
    top_score = {}
    for q in queries:
        sc = w.score(qvec[q.id], q.text).score
        cards = [i for i in rank_order(sc) if store.kinds[i] == 'card']
        top_score[q.id] = float(sc[cards[0]])
        per_query[q.id]['weighted_top_card_score'] = top_score[q.id]
    pos_top = np.array([top_score[q.id] for q in pos])
    neg_top = {q.id: top_score[q.id] for q in queries if not q.positive}

    return {
        'meta': {
            'run_at': datetime.now().isoformat(timespec='seconds'),
            'queries_file': Path(queries_path).relative_to(ROOT).as_posix() if Path(queries_path).is_relative_to(ROOT) else str(queries_path),
            'index_built_at': raw.get('builtAt'),
            'embedding_model': raw.get('embeddingModel'),
            'cards_in_index': len(card_ids),
            'passages_in_index': int((store.kinds == 'passage').sum()),
            'queries': len(queries),
            'on_topic': len(pos),
            'off_topic': len(queries) - len(pos),
            'on_topic_by_language': {lang: sum(1 for q in pos if q.language == lang) for lang in LANGUAGES},
            'embedding_calls': embedder.cache_info(),
            'default_thresholds': dict(DEFAULT_THRESHOLDS),
            'baseline': BASELINE,
            'bootstrap_samples': BOOTSTRAP_SAMPLES,
        },
        'ranking': ranking,
        'vs_baseline': comparisons,
        'thresholds': thresholds,
        'weighted_card_sweep': sweep,
        'best_tradeoff': best,
        'dense_card_sweep': dense_sweep,
        'dense_best_tradeoff': dense_best,
        'weighted_top_card_score': {
            'on_topic_min': float(pos_top.min()),
            'on_topic_p10': float(np.percentile(pos_top, 10)),
            'on_topic_median': float(np.median(pos_top)),
            'off_topic': neg_top,
        },
        'per_query': per_query,
    }


# ---------- the report ----------
def _f(x: float, digits: int = 3) -> str:
    return '-' if x != x else f'{x:.{digits}f}'


def _pct(x: float) -> str:
    return '-' if x != x else f'{100 * x:.0f}%'


def _table(header: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = ['| ' + ' | '.join(header) + ' |', '|' + '|'.join('---' for _ in header) + '|']
    lines += ['| ' + ' | '.join(r) + ' |' for r in rows]
    return '\n'.join(lines)


def ranking_table(res: Mapping[str, Any]) -> str:
    rows = [[s, *(_f(res['ranking'][s]['overall'][m]) for m in RANK_METRICS)] for s in STRATEGIES]
    return _table(['strategy', 'HR@1', 'R@3', 'MRR', 'nDCG@3'], rows)


def language_table(res: Mapping[str, Any], metric: str) -> str:
    n = res['meta']['on_topic_by_language']
    header = ['strategy', *(f'{name} (n={n[lang]})' for lang, name in LANGUAGES.items())]
    rows = [[s, *(_f(res['ranking'][s]['by_language'][lang][metric]) for lang in LANGUAGES)] for s in STRATEGIES]
    return _table(header, rows)


def comparison_table(res: Mapping[str, Any]) -> str:
    rows = []
    for s, c in res['vs_baseline'].items():
        row = [s]
        for m in ('hr@1', 'mrr', 'ndcg@3'):
            d = c[m]
            row.append(f"{d['diff']:+.3f} [{d['ci95'][0]:+.3f}, {d['ci95'][1]:+.3f}]")
        row.append(f"{c['mrr']['wins']}/{c['mrr']['losses']}")
        rows.append(row)
    return _table(['strategy', 'dHR@1 [95% CI]', 'dMRR [95% CI]', 'dnDCG@3 [95% CI]', 'MRR better/worse queries'], rows)


def threshold_table(res: Mapping[str, Any]) -> str:
    rows = [
        [
            s,
            t['gate'],
            _pct(t['precision']),
            _pct(t['coverage']),
            _pct(t['best_card_first']),
            _pct(t['silent_on_topic']),
            _pct(t['false_trigger']),
            _pct(t['false_trigger_4plus']),
            _f(t['cards_per_on_topic'], 2),
        ]
        for s, t in res['thresholds'].items()
    ]
    n4 = next(iter(res['thresholds'].values()))['n_off_topic_4plus']
    return _table(
        ['strategy', 'gate', 'card precision', 'coverage', 'best card first', 'no card (on-topic)', 'false triggers',
         f'false triggers, 4+ words (n={n4})', 'cards / on-topic query'],
        rows,
    )


def sweep_table(res: Mapping[str, Any], key: str = 'weighted_card_sweep', best_key: str = 'best_tradeoff') -> str:
    cur, best = res['meta']['default_thresholds']['card'], res[best_key]['card']
    rows = []
    for r in res[key]:
        mark = ' (current)' if r['card'] == cur else ''
        mark += ' (best J)' if r['card'] == best else ''
        rows.append([f"{r['card']:.2f}{mark}", _pct(r['precision']), _pct(r['coverage']), _pct(r['best_card_first']),
                     _pct(r['false_trigger']), _pct(r['false_trigger_4plus']), _f(r['youden_j'])])
    return _table(['card threshold', 'precision', 'coverage', 'best card first', 'false triggers', 'false triggers 4+ words', 'J'], rows)


def operating_points_table(res: Mapping[str, Any]) -> str:
    cur = res['meta']['default_thresholds']['card']
    points = [
        (f"weighted @ {cur:.2f} (current)", next(r for r in res['weighted_card_sweep'] if r['card'] == cur)),
        (f"weighted @ {res['best_tradeoff']['card']:.2f} (best J)", res['best_tradeoff']),
        (f"dense @ {res['dense_best_tradeoff']['card']:.2f} (best J)", res['dense_best_tradeoff']),
    ]
    n = res['meta']['on_topic_by_language']
    rows = [
        [name, _pct(r['precision']), _pct(r['coverage']), _pct(r['false_trigger']), _f(r['youden_j']),
         *(_pct(r['coverage_by_language'][lang]) for lang in LANGUAGES)]
        for name, r in points
    ]
    return _table(['operating point', 'precision', 'coverage', 'false triggers', 'J',
                   *(f'coverage {name} (n={n[lang]})' for lang, name in LANGUAGES.items())], rows)


def render_report(res: Mapping[str, Any]) -> str:
    m = res['meta']
    by_lang = ', '.join(f"{m['on_topic_by_language'][k]} {v}" for k, v in LANGUAGES.items())
    dist = res['weighted_top_card_score']
    neg = ', '.join(f'{k} {v:.3f}' for k, v in sorted(dist['off_topic'].items(), key=lambda kv: -kv[1]))
    best = res['best_tradeoff']
    cur = next(r for r in res['weighted_card_sweep'] if r['card'] == m['default_thresholds']['card'])
    parts = [
        '# Retrieval benchmark (cards)',
        '',
        f"Run {m['run_at']}, index built {m['index_built_at']} ({m['cards_in_index']} cards, {m['passages_in_index']} passages), "
        f"embedding model {m['embedding_model']}. Queries: `{m['queries_file']}`, {m['on_topic']} on-topic ({by_lang}) "
        f"and {m['off_topic']} off-topic. Each query was embedded once ({m['embedding_calls']['misses']} embeddings) and "
        'scored under every strategy. Default thresholds: '
        + ', '.join(f'{k} {v}' for k, v in m['default_thresholds'].items())
        + '.',
        '',
        '## Ranking quality (on-topic queries, card ranking)',
        '',
        'HR@1: top card relevant. R@3: share of relevant cards in the top 3. MRR: 1 / rank of the first relevant card. '
        'nDCG@3: graded (2 = best card, 1 = also useful).',
        '',
        ranking_table(res),
        '',
        '### By language: MRR',
        '',
        language_table(res, 'mrr'),
        '',
        '### By language: nDCG@3',
        '',
        language_table(res, 'ndcg@3'),
        '',
        '### By language: HR@1',
        '',
        language_table(res, 'hr@1'),
        '',
        f"### Difference from '{BASELINE}' (paired bootstrap, {m['bootstrap_samples']} resamples of the on-topic queries)",
        '',
        'An interval that contains 0 means the difference is not clear on this set.',
        '',
        comparison_table(res),
        '',
        '## Threshold behaviour of retrieve() with the default thresholds',
        '',
        'card precision: correct cards / cards returned over all queries. coverage: on-topic queries with at least one '
        'relevant card. best card first: the first card returned is the grade-2 card. false triggers: off-topic queries '
        "that get any card. gate: what the thresholds are compared with ('cos' for strategies whose own scores are not "
        'cosine-scaled).',
        '',
        threshold_table(res),
        '',
        f"## Card-threshold sweep for '{BASELINE}' (secondCardWithin {m['default_thresholds']['secondCardWithin']})",
        '',
        "J = coverage - false-trigger rate (Youden's J); ties go to higher precision, then the threshold nearest the current one.",
        '',
        sweep_table(res),
        '',
        f"Best trade-off: card threshold {best['card']:.2f} (J {best['youden_j']:.3f}, coverage {_pct(best['coverage'])}, "
        f"false triggers {_pct(best['false_trigger'])}, precision {_pct(best['precision'])}); current {m['default_thresholds']['card']:.2f} "
        f"has J {cur['youden_j']:.3f}. Highest off-topic top-card score: {max(dist['off_topic'].values()):.4f}, so the best-J "
        f"threshold clears it by {best['card'] - max(dist['off_topic'].values()):.4f} and the current one by "
        f"{m['default_thresholds']['card'] - max(dist['off_topic'].values()):.4f}.",
        '',
        "### Operating points (each strategy at its own best card threshold)",
        '',
        "The default 0.36 was calibrated for 'weighted', whose scores include a keyword bonus of up to +0.08, so 'dense' is "
        'also swept (0.20 to 0.45; full table in results.json) to compare the two fairly.',
        '',
        operating_points_table(res),
        '',
        f"Top card score under '{BASELINE}': on-topic minimum {dist['on_topic_min']:.3f}, 10th percentile {dist['on_topic_p10']:.3f}, "
        f"median {dist['on_topic_median']:.3f}. Off-topic: {neg}.",
        '',
        '## Caveats',
        '',
        f"- Small set: {m['on_topic']} on-topic and {m['off_topic']} off-topic queries. One off-topic query is "
        f"{100 / max(1, m['off_topic']):.0f} points of false-trigger rate; one on-topic query is {100 / max(1, m['on_topic']):.1f} points of coverage.",
        '- Queries and labels were written by an AI from the card texts (and reviewed by a second AI), so they are closer '
        'to the cards than real messages and scores are likely optimistic. Grade-1 labels are judgement calls.',
        '- Cards only: manual passages and the passage threshold are not evaluated.',
        '- Single messages: the app joins short and medium messages with the previous turn before searching.',
        "- The keyword tokenizer only reads Latin letters, so 'bm25' and 'tfidf' cannot match Devanagari Hindi at all.",
        "- The default thresholds were calibrated for cosine-scaled scores; for 'bm25', 'tfidf' and 'rrf' they are applied to "
        'cosine similarity (the retriever default), so their threshold rows mostly reflect the dense gate.',
        '',
    ]
    return '\n'.join(parts)


def summary_text(res: Mapping[str, Any]) -> str:
    """A plain-ASCII summary for the console."""
    lines = ['Ranking (on-topic, cards):', ranking_table(res), '', 'Difference from weighted:', comparison_table(res), '',
             'Thresholds (defaults):', threshold_table(res), '', 'Weighted card-threshold sweep:', sweep_table(res), '',
             'Operating points:', operating_points_table(res)]
    return '\n'.join(lines)


def write_results(res: Mapping[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=False)
    (out_dir / 'results.json').write_text(json.dumps(res, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    (out_dir / 'report.md').write_text(render_report(res), encoding='utf-8')


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog='python -m saathi.rag.evaluate', description=__doc__.splitlines()[0])
    parser.add_argument('--queries', type=Path, default=QUERIES_FILE, help='labelled queries (default eval/retrieval.json)')
    parser.add_argument('--out', type=Path, default=None, help='output folder (default eval/results/<YYYY-MM-DD-HH-MM>_retrieval)')
    parser.add_argument('--no-write', action='store_true', help='print the tables without writing results')
    args = parser.parse_args(argv)
    if not INDEX_FILE.exists():
        raise SystemExit('No knowledge index. Run `python -m saathi.kb.ingest` first.')
    print(f"Embedding queries via {os.environ.get('OLLAMA_URL') or 'http://127.0.0.1:11434'} ...", file=sys.stderr)
    res = asyncio.run(run(args.queries))
    print(summary_text(res))
    if not args.no_write:
        out = args.out or RESULTS_DIR / f"{datetime.now():%Y-%m-%d-%H-%M}_retrieval"
        write_results(res, out)
        print(f'\nWrote {out / "results.json"} and {out / "report.md"}')


if __name__ == '__main__':
    main()

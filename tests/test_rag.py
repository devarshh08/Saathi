"""Tests for saathi.rag (standard library unittest).

    .venv\\Scripts\\python.exe -m unittest discover -s tests -v

The equivalence test needs the knowledge index (knowledge/index/index.json) and a running Ollama
with the embedding model; set OLLAMA_URL if it isn't on the default port. It is skipped otherwise.
"""

from __future__ import annotations

import asyncio
import base64
import math
import re
import sys
import unittest
from array import array
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from saathi.embed import to_base64  # noqa: E402
from saathi.rag import (  # noqa: E402
    BM25,
    Document,
    Embedder,
    HybridRetriever,
    NumpyVectorStore,
    RAGPipeline,
    RetrieverConfig,
    TfidfIndex,
    build_query,
    mmr_select,
    reciprocal_rank_fusion,
    weighted_fusion,
)
from saathi.rag import metrics as M  # noqa: E402
from saathi.rag.chunking import chunk_pages  # noqa: E402
from saathi.rag.documents import decode_vector, load_documents, read_index  # noqa: E402
from saathi.rag.fusion import max_normalise, rank_order  # noqa: E402

TOY = ['anxiety anxiety sleep', 'sleep routine', 'exercise mood']


class BM25Test(unittest.TestCase):
    """N = 3 documents of lengths 3, 2, 2 (avgdl = 7/3), k1 = 1.2, b = 0.75."""

    def setUp(self) -> None:
        self.bm25 = BM25.from_texts(TOY)

    def test_idf(self) -> None:
        # idf(anxiety) = ln(1 + (3 - 1 + 0.5) / (1 + 0.5)) = ln(8/3)
        self.assertAlmostEqual(self.bm25.idf('anxiety'), math.log(8 / 3), places=12)
        self.assertAlmostEqual(self.bm25.idf('anxiety'), 0.9808292530117263, places=12)
        # idf(sleep) = ln(1 + (3 - 2 + 0.5) / (2 + 0.5)) = ln(1.6)
        self.assertAlmostEqual(self.bm25.idf('sleep'), 0.47000362924573563, places=12)

    def test_scores_match_hand_computation(self) -> None:
        # d0: K = 1.2 * (0.25 + 0.75 * 3 / (7/3)) = 1.4571428...
        #     anxiety (f=2): 0.98083 * 2 * 2.2 / (2 + K) = 1.24833; sleep (f=1): 0.47000 * 2.2 / (1 + K) = 0.42082
        # d1: K = 1.2 * (0.25 + 0.75 * 2 / (7/3)) = 1.0714285...; sleep: 0.47000 * 2.2 / (1 + K) = 0.49918
        scores = self.bm25.scores('anxiety sleep')
        np.testing.assert_allclose(scores, [1.6691453431260639, 0.4991762683023676, 0.0], rtol=0, atol=1e-12)

    def test_distinct_terms_and_unknown_words(self) -> None:
        np.testing.assert_array_equal(self.bm25.scores('sleep sleep'), self.bm25.scores('sleep'))
        np.testing.assert_array_equal(self.bm25.scores('zebra'), np.zeros(3))
        np.testing.assert_array_equal(self.bm25.scores(''), np.zeros(3))

    def test_stop_words_and_short_words_are_ignored(self) -> None:
        np.testing.assert_array_equal(self.bm25.scores('the sleep of my mind'), self.bm25.scores('sleep mind'))


class TfidfTest(unittest.TestCase):
    """Smooth idf: ln((1 + 3) / (1 + df)) + 1, so idf(anxiety) = ln 2 + 1, idf(sleep) = ln(4/3) + 1."""

    def test_cosine_scores(self) -> None:
        tfidf = TfidfIndex.from_texts(TOY)
        # q = [sleep: i_s]; d0 = [anxiety: 2 i_a, sleep: i_s]; d1 = [sleep: i_s, routine: i_a]
        # cos(q, d0) = i_s / sqrt((2 i_a)^2 + i_s^2), cos(q, d1) = i_s / sqrt(i_s^2 + i_a^2)
        np.testing.assert_allclose(tfidf.scores('sleep'), [0.35543246785041743, 0.6053485081062916, 0.0], atol=1e-12)
        # cos(q, d0) for q = [anxiety: i_a, sleep: i_s] = (2 i_a^2 + i_s^2) / (|q| |d0|)
        self.assertAlmostEqual(tfidf.scores('anxiety sleep')[0], 0.9591463953147307, places=12)
        self.assertAlmostEqual(tfidf.scores('mood exercise')[2], 1.0, places=12)
        np.testing.assert_array_equal(tfidf.scores('zebra'), np.zeros(3))

    def test_sublinear_tf(self) -> None:
        tfidf = TfidfIndex.from_texts(TOY, sublinear_tf=True)
        # d0's anxiety weight becomes (1 + ln 2) * i_a
        self.assertAlmostEqual(tfidf.scores('sleep')[0], 0.4097416099937816, places=12)


class FusionTest(unittest.TestCase):
    def test_rrf_ordering(self) -> None:
        fused = reciprocal_rank_fusion([[0, 1, 2], [2, 0, 1]], n=3, k=60)
        np.testing.assert_allclose(fused, [1 / 61 + 1 / 62, 1 / 62 + 1 / 63, 1 / 63 + 1 / 61])
        self.assertEqual(rank_order(fused).tolist(), [0, 2, 1])

    def test_rrf_partial_rankings_and_weights(self) -> None:
        fused = reciprocal_rank_fusion([[3, 1], [1]], n=4, k=1)
        np.testing.assert_allclose(fused, [0.0, 1 / 3 + 1 / 2, 0.0, 1 / 2])
        weighted = reciprocal_rank_fusion([[0, 1], [1, 0]], n=2, k=60, weights=[2.0, 1.0])
        self.assertGreater(weighted[0], weighted[1])

    def test_weighted_fusion(self) -> None:
        dense = np.array([0.5, 0.4, 0.3])
        sparse = np.array([0.0, 4.0, 2.0])
        np.testing.assert_allclose(weighted_fusion(dense, sparse, 0.1), [0.5, 0.5, 0.35])
        # No keyword matches at all: the floor keeps it a no-op instead of dividing by zero.
        np.testing.assert_array_equal(max_normalise(np.zeros(3)), np.zeros(3))

    def test_rank_order_is_stable(self) -> None:
        self.assertEqual(rank_order(np.array([0.2, 0.5, 0.2, 0.5])).tolist(), [1, 3, 0, 2])
        self.assertEqual(rank_order(np.array([0.0, 2.0, 1.0]), min_score=0.0).tolist(), [1, 2])


def _unit(*v: float) -> np.ndarray:
    a = np.asarray(v, dtype=np.float64)
    return a / np.linalg.norm(a)


class MMRTest(unittest.TestCase):
    def setUp(self) -> None:
        # a and b are near-duplicates; c is different but less relevant.
        self.vecs = np.vstack([_unit(1, 0, 0), _unit(0.99, 0.14, 0), _unit(0.6, 0, 0.8)])
        self.relevance = np.array([0.9, 0.89, 0.7])

    def test_picks_a_diverse_second_item(self) -> None:
        # Second pick: b scores 0.5 * 0.89 - 0.5 * 0.99 < 0, c scores 0.5 * 0.7 - 0.5 * 0.6 > 0.
        self.assertEqual(mmr_select(self.relevance, self.vecs, k=2, lambda_=0.5), [0, 2])

    def test_lambda_one_is_pure_relevance(self) -> None:
        self.assertEqual(mmr_select(self.relevance, self.vecs, k=3, lambda_=1.0), [0, 1, 2])

    def test_k_larger_than_candidates(self) -> None:
        self.assertEqual(sorted(mmr_select(self.relevance, self.vecs, k=10)), [0, 1, 2])
        self.assertEqual(mmr_select(self.relevance[:0], self.vecs[:0], k=2), [])


class MetricsTest(unittest.TestCase):
    ranked = ['a', 'b', 'c', 'd', 'e']
    relevant = {'b', 'd', 'x'}

    def test_precision_recall_hit_rate(self) -> None:
        self.assertAlmostEqual(M.precision_at_k(self.ranked, self.relevant, 3), 1 / 3)
        self.assertAlmostEqual(M.precision_at_k(self.ranked, self.relevant, 5), 2 / 5)
        self.assertAlmostEqual(M.precision_at_k(self.ranked, self.relevant, 10), 2 / 10)
        self.assertAlmostEqual(M.recall_at_k(self.ranked, self.relevant, 5), 2 / 3)
        self.assertAlmostEqual(M.recall_at_k(self.ranked, set(), 5), 0.0)
        self.assertEqual(M.hit_rate_at_k(self.ranked, self.relevant, 1), 0.0)
        self.assertEqual(M.hit_rate_at_k(self.ranked, self.relevant, 2), 1.0)
        with self.assertRaises(ValueError):
            M.precision_at_k(self.ranked, self.relevant, 0)

    def test_reciprocal_rank(self) -> None:
        self.assertEqual(M.reciprocal_rank(self.ranked, self.relevant), 0.5)
        self.assertEqual(M.reciprocal_rank(self.ranked, {'z'}), 0.0)
        mrr = M.mean_reciprocal_rank([(self.ranked, self.relevant), (['d', 'a'], {'a'}), (['q'], {'z'})])
        self.assertAlmostEqual(mrr, (0.5 + 0.5 + 0.0) / 3)

    def test_ndcg_binary(self) -> None:
        dcg = 1 / math.log2(3) + 1 / math.log2(5)  # hits at ranks 2 and 4
        idcg = 1 + 1 / math.log2(3) + 1 / math.log2(4)  # three relevant documents, ideally at ranks 1-3
        self.assertAlmostEqual(M.dcg_at_k(self.ranked, self.relevant, 5), dcg)
        self.assertAlmostEqual(M.ndcg_at_k(self.ranked, self.relevant, 5), dcg / idcg)
        self.assertAlmostEqual(M.ndcg_at_k(['b', 'd', 'x'], self.relevant, 3), 1.0)
        self.assertEqual(M.ndcg_at_k(self.ranked, set(), 5), 0.0)

    def test_ndcg_graded(self) -> None:
        grades = {'a': 3, 'c': 1, 'e': 2}
        dcg = 3 + 1 / math.log2(4) + 2 / math.log2(6)
        idcg = 3 + 2 / math.log2(3) + 1 / math.log2(4)
        self.assertAlmostEqual(M.ndcg_at_k(self.ranked, grades, 5), dcg / idcg)
        dcg_exp = 7 + 1 / math.log2(4) + 3 / math.log2(6)
        idcg_exp = 7 + 3 / math.log2(3) + 1 / math.log2(4)
        self.assertAlmostEqual(M.ndcg_at_k(self.ranked, grades, 5, exponential=True), dcg_exp / idcg_exp)


# ---------- the chunker, against the original saathi/kb/extract.py implementation ----------
_OLD_WS = '[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]'
_OLD_WS_CHARS = '\t\n\v\f\r \u00a0\u1680' + ''.join(chr(c) for c in range(0x2000, 0x200B)) + '\u2028\u2029\u202f\u205f\u3000\ufeff'
_OLD_HYPHEN_BREAK = re.compile(r'([A-Za-z0-9_])-\n([A-Za-z0-9_])')
_OLD_NEWLINE = re.compile(r'[ \t]*\n[ \t]*')
_OLD_MULTI_WS = re.compile(rf'{_OLD_WS}{{2,}}')
_OLD_WS_RUN = re.compile(rf'{_OLD_WS}+')
_OLD_SENTENCE_SPLIT = re.compile(rf'(?:(?<=[.!?])|(?<=[.!?]["\u201d\u2019)])){_OLD_WS}+(?=[A-Z"\u201c\u2018(])')


def old_chunk_pages(pages: list[dict], target: int = 220, overlap: int = 40) -> list[dict]:
    """The chunker exactly as it was in saathi/kb/extract.py before the RAG package."""

    def js_trim(s: str) -> str:
        return s.strip(_OLD_WS_CHARS)

    sentences: list[dict] = []
    for p in pages:
        flat = _OLD_HYPHEN_BREAK.sub(r'\1\2', p['text'])
        flat = _OLD_NEWLINE.sub(' ', flat)
        flat = js_trim(_OLD_MULTI_WS.sub(' ', flat))
        for s in _OLD_SENTENCE_SPLIT.split(flat):
            t = js_trim(s)
            if t:
                sentences.append({'page': p['page'], 'text': t, 'words': len(_OLD_WS_RUN.split(t))})
    chunks: list[dict] = []
    cur: list[dict] = []
    words = 0

    def flush() -> None:
        nonlocal cur, words
        if not cur:
            return
        chunks.append({'page': cur[0]['page'], 'text': ' '.join(s['text'] for s in cur)})
        keep: list[dict] = []
        kw = 0
        i = len(cur) - 1
        while i >= 0 and kw < overlap:
            keep.insert(0, cur[i])
            kw += cur[i]['words']
            i -= 1
        cur = keep if kw < words else []
        words = sum(s['words'] for s in cur)

    for s in sentences:
        if s['words'] > target * 2:
            continue
        cur.append(s)
        words += s['words']
        if words >= target:
            flush()
    if words > 60:
        flush()
    return chunks


def _synthetic_pages() -> list[dict]:
    rng = np.random.default_rng(7)
    vocab = 'thought feeling worry body breath evidence pattern habit sleep morning evening friend family work study'.split()
    pages = []
    for page in range(1, 9):
        sentences = []
        for _ in range(int(rng.integers(5, 40))):
            n = int(rng.integers(3, 45))
            words = [str(rng.choice(vocab)) for _ in range(n)]
            words[0] = words[0].capitalize()
            end = str(rng.choice(['.', '!', '?', '."', '.)', '.\u201d']))
            sentences.append(' '.join(words) + end)
        text = '  '.join(sentences)
        text = text.replace('worry body', 'wor-\nry body').replace('habit sleep', 'habit\n sleep \t')
        if page == 4:
            text += ' ' + ' '.join(['table'] * 600) + '.'  # an overlong "sentence" is skipped
        pages.append({'page': page, 'text': text})
    return pages


class ChunkerTest(unittest.TestCase):
    def test_kb_uses_the_shared_chunker(self) -> None:
        from saathi.kb import extract

        self.assertIs(extract.chunk_pages, chunk_pages)

    def test_identical_to_old_chunker(self) -> None:
        pages = _synthetic_pages()
        for target, overlap in [(220, 40), (100, 20), (50, 0), (30, 60)]:
            with self.subTest(target=target, overlap=overlap):
                self.assertEqual(chunk_pages(pages, target, overlap), old_chunk_pages(pages, target, overlap))

    def test_identical_on_the_exercise_cards(self) -> None:
        cards = sorted((Path(__file__).resolve().parents[1] / 'knowledge' / 'cards').glob('*.md'))
        if not cards:
            self.skipTest('no cards in knowledge/cards')
        pages = [{'page': i + 1, 'text': f.read_text(encoding='utf-8')} for i, f in enumerate(cards)]
        self.assertEqual(chunk_pages(pages), old_chunk_pages(pages))
        self.assertEqual(chunk_pages(pages, 80, 15), old_chunk_pages(pages, 80, 15))


# ---------- query building, vector store, embedder, pipeline ----------
class QueryBuilderTest(unittest.TestCase):
    history = [
        {'role': 'user', 'content': 'I panic before presentations'},
        {'role': 'assistant', 'content': 'Shall we try paced breathing?'},
    ]

    def test_rules(self) -> None:
        self.assertIsNone(build_query('ok thanks', self.history))
        self.assertIsNone(build_query('yes let us', self.history))  # three words
        self.assertEqual(build_query('yes, let us try that', self.history), 'Shall we try paced breathing?\nyes, let us try that')
        medium = 'and it gets worse when my manager is in the room watching me'  # 13 words
        self.assertEqual(build_query(medium, self.history), f'I panic before presentations\n{medium}')
        long = ' '.join(['word'] * 25)
        self.assertEqual(build_query(long, self.history), long)
        self.assertEqual(build_query('yes, let us try that', []), 'yes, let us try that')

    def test_leading_whitespace_counts_like_javascript(self) -> None:
        # ' a b c'.split(/\s+/) has four elements in JavaScript (the first is empty).
        self.assertIsNotNone(build_query(' one two three', []))


def _store(vectors: np.ndarray, kinds: list[str]) -> NumpyVectorStore:
    docs = [Document(id=f'd{i}', kind=k, title=f'T{i}', text=f'text {i}', raw={'id': f'd{i}', 'kind': k}) for i, k in enumerate(kinds)]  # type: ignore[arg-type]
    return NumpyVectorStore(docs, vectors)


class VectorStoreTest(unittest.TestCase):
    def test_top_k_matches_full_sort(self) -> None:
        rng = np.random.default_rng(0)
        v = rng.normal(size=(200, 16)).astype(np.float32)
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        kinds = ['card' if i % 5 == 0 else 'passage' for i in range(200)]
        store = _store(v, kinds)
        q = v[3]
        sims = v.astype(np.float64) @ q.astype(np.float64)
        top = store.top_k(q, 7)
        self.assertEqual([i for i, _ in top], np.argsort(-sims, kind='stable')[:7].tolist())
        self.assertEqual(top[0][0], 3)
        cards = store.top_k(q, 3, kind='card')
        self.assertTrue(all(kinds[i] == 'card' for i, _ in cards))
        self.assertEqual(len(store.top_k(q, 1000, kind='card')), 40)

    def test_base64_round_trip(self) -> None:
        vec = [0.25, -0.5, 1e-3, 0.75]
        np.testing.assert_array_equal(decode_vector(to_base64(vec)), np.asarray(vec, dtype=np.float32))
        docs, matrix = load_documents({'items': [{'id': 'a', 'kind': 'card', 'title': 'A', 'text': 't', 'vec': to_base64(vec)}]})
        self.assertEqual(matrix.shape, (1, 4))
        self.assertNotIn('vec', docs[0].raw)

    def test_wrong_query_dimension(self) -> None:
        store = _store(np.eye(3, dtype=np.float32), ['card'] * 3)
        with self.assertRaises(ValueError):
            store.similarities(np.ones(4))


class _FakeEmbed:
    """Maps each text to a fixed unit vector and counts requests."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def __call__(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [list(_unit(len(t) % 7 + 1, 1.0, 2.0)) for t in texts]


class EmbedderTest(unittest.TestCase):
    def test_batching_and_lru_cache(self) -> None:
        fake = _FakeEmbed()
        emb = Embedder(embed_fn=fake, batch_size=2, cache_size=2)
        out = asyncio.run(emb.embed_queries(['a', 'bb', 'ccc', 'a']))
        self.assertEqual(out.shape, (4, 3))
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual([len(c) for c in fake.calls], [2, 1])  # three distinct queries, batches of two
        self.assertTrue(fake.calls[0][0].startswith('task: search result | query: '))
        asyncio.run(emb.embed_query('ccc'))  # cached
        self.assertEqual(len(fake.calls), 2)
        asyncio.run(emb.embed_query('a'))  # evicted (cache size 2), embedded again
        self.assertEqual(len(fake.calls), 3)
        docs = asyncio.run(emb.embed_documents(['body'], ['Title']))
        self.assertEqual(fake.calls[-1], ['title: Title | text: body'])
        self.assertEqual(docs.shape, (1, 3))


class PipelineTest(unittest.TestCase):
    def test_skips_short_messages_and_builds_note(self) -> None:
        v = np.vstack([_unit(1, 0, 0), _unit(0, 1, 0)]).astype(np.float32)
        docs = [
            Document(id='card:x', kind='card', title='Breathing', text='## How to guide it\nSlowly.\n## Background\nLong.',
                     raw={'id': 'card:x', 'kind': 'card', 'title': 'Breathing', 'text': '## How to guide it\nSlowly.\n## Background\nLong.'}),
            Document(id='m:0', kind='passage', title='Manual', text='Passage text.', page=4,
                     raw={'id': 'm:0', 'kind': 'passage', 'title': 'Manual', 'text': 'Passage text.', 'page': 4}),
        ]

        async def embed(texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0, 0.0] for _ in texts]

        retriever = HybridRetriever(NumpyVectorStore(docs, v), RetrieverConfig(), Embedder(embed_fn=embed))
        pipeline = RAGPipeline(retriever)
        self.assertEqual(asyncio.run(pipeline.retrieve('ok thanks', [])), (None, []))
        note, sources = asyncio.run(pipeline.retrieve('I want to learn slow breathing today', []))
        self.assertEqual(sources, [{'kind': 'card', 'id': 'card:x', 'title': 'Breathing'}])
        self.assertIn('Technique that may fit: Breathing\n## How to guide it\nSlowly.', note)
        self.assertNotIn('Background', note)
        self.assertEqual(asyncio.run(RAGPipeline(None).retrieve('a long enough message here', [])), (None, []))

    def test_strategies_run(self) -> None:
        rng = np.random.default_rng(1)
        v = rng.normal(size=(30, 8)).astype(np.float32)
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        words = 'sleep worry panic breath anger grief study friend'.split()
        docs = [
            Document(id=f'd{i}', kind='card' if i < 5 else 'passage', title=f'T{i}', text=f'{words[i % 8]} {words[(i * 3) % 8]}',  # type: ignore[arg-type]
                     raw={'id': f'd{i}', 'kind': 'card' if i < 5 else 'passage', 'title': f'T{i}', 'text': f'{words[i % 8]} {words[(i * 3) % 8]}'})
            for i in range(30)
        ]
        q = v[7]
        for strategy in ('dense', 'bm25', 'tfidf', 'weighted', 'rrf'):
            with self.subTest(strategy=strategy):
                cfg = RetrieverConfig(strategy=strategy, thresholds={'card': -1.0, 'secondCardWithin': 9.0, 'passage': -1.0},
                                      max_passages=3, mmr=True)
                r = HybridRetriever(NumpyVectorStore(docs, v), cfg)
                ranked = r.rank(q, 'panic sleep')
                self.assertEqual(len(ranked), 30)
                self.assertEqual([h['score'] for h in ranked], sorted((h['score'] for h in ranked), reverse=True))
                hits = r.select(q, 'panic sleep')
                self.assertEqual(len(hits['cards']), 2)
                self.assertEqual(len(hits['passages']), 3)
        with self.assertRaises(ValueError):
            RetrieverConfig(strategy='magic')  # type: ignore[arg-type]


# ---------- equivalence with the original knowledge.search ----------
EQUIVALENCE_QUERIES = [
    'My guide said my draft was undergraduate level in front of everyone and I feel like such a failure',
    "I can't stop worrying about everything, especially at night, what if I fail my exams",
    "I just lie in bed all day, I don't feel like doing anything anymore",
    "My heart starts racing and I feel like I can't breathe, I thought I was dying",
    'I keep putting off my thesis writing and then I feel guilty',
    'Everyone in my lab is doing better than me, my parents spent so much on me',
    'My grandmother passed away last month and I keep thinking about her',
    "I snapped at my roommate again, I don't know why I get so angry",
    'I need to tell my guide I need more time but I am scared to talk to him',
    'I have no friends in this new city, I eat alone every day',
    'ok thanks',
    'Mujhe bahut tension ho rahi hai exams ki, neend nahi aa rahi',
    'How do I challenge negative automatic thoughts with evidence?',
    'I wake up at 3am every night and my mind races about money',
    'what is behavioural activation and how do I schedule pleasant activities',
]

_OLD_STOP = frozenset(
    'a an and are as at be but by for from has have he her his i if in is it its me my of on or our she so that the their them they this to was we were what when which who will with you your not do does did just very really can could would should about into than then there these those been being am im ive dont cant feel feeling like get got'.split(' ')
)
_OLD_WORD = re.compile(r"[a-z][a-z'-]+")


def _old_tokenize(text: str) -> list[str]:
    return [w for w in _OLD_WORD.findall(text.lower()) if len(w) > 2 and w not in _OLD_STOP]


def _old_js(value: object) -> str:
    if value is None:
        return 'null'
    if isinstance(value, list):
        return ','.join('' if v is None else _old_js(v) for v in value)
    return str(value)


class OldKnowledgeSearch:
    """The original saathi/knowledge.py search, kept here as the reference: pure Python,
    cosine via math.sumprod over float32 arrays, BM25 per item, score = cos + 0.08 * kw / max kw."""

    def __init__(self, raw_index: dict) -> None:
        self.items = []
        for it in raw_index['items']:
            meta = it.get('meta')
            keywords = meta.get('keywords') if isinstance(meta, dict) else None
            title = _old_js(it['title']) if 'title' in it else 'undefined'
            text = _old_js(it['text']) if 'text' in it else 'undefined'
            tokens = _old_tokenize(f"{title} {'' if keywords is None else _old_js(keywords)} {text}")
            vec = array('f')
            s = it['vec'].strip()
            vec.frombytes(base64.b64decode(s + '=' * (-len(s) % 4)))
            self.items.append({**it, 'vec': vec, 'tf': Counter(tokens), 'len': len(tokens)})
        self.df: Counter[str] = Counter()
        for it in self.items:
            self.df.update(it['tf'].keys())
        self.avg_len = sum(it['len'] for it in self.items) / (len(self.items) or 1)

    def bm25(self, item: dict, terms: list[str]) -> float:
        n = len(self.items)
        s = 0.0
        for t in terms:
            f = item['tf'].get(t)
            if not f:
                continue
            idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
            s += (idf * f * 2.2) / (f + 1.2 * (0.25 + 0.75 * (item['len'] / self.avg_len)))
        return s

    def search(self, qv: list[float], query: str) -> list[dict]:
        terms = list(dict.fromkeys(_old_tokenize(query)))
        scored = [{'it': it, 'cos': math.sumprod(qv, it['vec']), 'kw': self.bm25(it, terms)} for it in self.items]
        max_kw = max([1e-6, *(s['kw'] for s in scored)])
        for s in scored:
            s['score'] = s['cos'] + 0.08 * (s['kw'] / max_kw)
        return sorted(scored, key=lambda s: s['score'], reverse=True)

    def retrieve(self, qv: list[float], query: str) -> dict:
        ranked = self.search(qv, query)
        card_hits = [s for s in ranked if s['it'].get('kind') == 'card' and s['score'] >= 0.36]
        cards = [s for i, s in enumerate(card_hits) if i == 0 or (i == 1 and card_hits[0]['score'] - s['score'] <= 0.05)]
        passages = [s for s in ranked if s['it'].get('kind') == 'passage' and s['score'] >= 0.45][:1]
        return {'cards': cards, 'passages': passages}


class BM25MatchesOldFormulaTest(unittest.TestCase):
    """Default BM25 (k1 = 1.2, b = 0.75, same tokenizer and keyword text) equals the old per-item
    formula bit for bit on the real index; needs no embedding model."""

    def test_bit_identical_on_the_index(self) -> None:
        from saathi.config import INDEX_FILE

        if not INDEX_FILE.exists():
            self.skipTest('no knowledge index')
        raw = read_index(INDEX_FILE)
        old = OldKnowledgeSearch(raw)
        new = HybridRetriever(NumpyVectorStore.from_index(raw)).bm25
        for q in EQUIVALENCE_QUERIES + ['panic panic attacks', "don't worry-tree self-compassion", '']:
            with self.subTest(query=q):
                terms = list(dict.fromkeys(_old_tokenize(q)))
                expected = [old.bm25(it, terms) for it in old.items]
                self.assertEqual(new.scores(q).tolist(), expected)


class EquivalenceTest(unittest.TestCase):
    """The new default 'weighted' strategy ranks and scores exactly like the old knowledge.search."""

    @classmethod
    def setUpClass(cls) -> None:
        from saathi.config import INDEX_FILE, config

        if not INDEX_FILE.exists():
            raise unittest.SkipTest('no knowledge index (run python -m saathi.kb.ingest)')
        cls.raw = read_index(INDEX_FILE)
        if cls.raw.get('embeddingModel') != config.get('embeddingModel'):
            raise unittest.SkipTest('the knowledge index was built with another embedding model')
        cls.embedder = Embedder()
        try:  # one batched request for all fifteen queries
            cls.qvecs = asyncio.run(cls.embedder.embed_queries(EQUIVALENCE_QUERIES))
        except Exception as err:  # noqa: BLE001
            raise unittest.SkipTest(f'Ollama embedding not available ({type(err).__name__}: {err}); set OLLAMA_URL') from err
        cls.old = OldKnowledgeSearch(cls.raw)
        cls.new = HybridRetriever(NumpyVectorStore.from_index(cls.raw), RetrieverConfig(), cls.embedder)

    def test_rankings_and_scores_match(self) -> None:
        for q, qv in zip(EQUIVALENCE_QUERIES, self.qvecs):
            with self.subTest(query=q):
                old = self.old.search(qv.tolist(), q)
                new = self.new.rank(qv, q)
                self.assertEqual([h['it']['id'] for h in new], [s['it']['id'] for s in old])
                for key in ('cos', 'kw', 'score'):
                    diff = max(abs(a[key] - b[key]) for a, b in zip(old, new))
                    self.assertLess(diff, 1e-6, key)

    def test_selection_matches(self) -> None:
        selected = 0
        for q, qv in zip(EQUIVALENCE_QUERIES, self.qvecs):
            with self.subTest(query=q):
                old = self.old.retrieve(qv.tolist(), q)
                new = self.new.select(qv, q)
                for kind in ('cards', 'passages'):
                    self.assertEqual([h['it']['id'] for h in new[kind]], [s['it']['id'] for s in old[kind]])
                    selected += len(new[kind])
        self.assertGreater(selected, 0)

    def test_knowledge_module_uses_the_same_ranking(self) -> None:
        from saathi import knowledge as K

        if K.load_index() is None:
            self.skipTest('knowledge index not usable')
        retriever = K.get_retriever()
        assert retriever is not None
        retriever.embedder = self.embedder  # its cache already holds the query vectors
        for q, qv in zip(EQUIVALENCE_QUERIES[:5], self.qvecs[:5]):
            ranked = asyncio.run(K.search(q))
            old = self.old.search(qv.tolist(), q)
            self.assertEqual([h['it']['id'] for h in ranked], [s['it']['id'] for s in old])
            hits = asyncio.run(K.retrieve(q))
            self.assertEqual(K.sources_for(hits), K.sources_for(self.old.retrieve(qv.tolist(), q)))



# ---------- edge cases and standard definitions ----------
class StandardDefinitionsTest(unittest.TestCase):
    def test_tfidf_raw_idf(self) -> None:
        tfidf = TfidfIndex.from_texts(TOY, smooth_idf=False)
        # idf = ln(N / n_t) + 1: anxiety ln 3 + 1, sleep ln 1.5 + 1, routine ln 3 + 1
        j = tfidf.index.vocabulary
        np.testing.assert_allclose(tfidf.idf_[[j['anxiety'], j['sleep']]], [math.log(3) + 1, math.log(1.5) + 1])
        i_a, i_s = math.log(3) + 1, math.log(1.5) + 1
        self.assertAlmostEqual(tfidf.scores('sleep')[1], i_s / math.hypot(i_s, i_a), places=12)

    def test_bm25_length_normalisation(self) -> None:
        # Same term frequency, longer document -> lower score (b > 0); b = 0 removes the effect.
        texts = ['panic', 'panic breath breath breath breath']
        self.assertGreater(*BM25.from_texts(texts).scores('panic'))
        s = BM25.from_texts(texts, b=0.0).scores('panic')
        self.assertAlmostEqual(s[0], s[1], places=12)
        # Term-frequency saturation: f (k1 + 1) / (f + k1) for b = 0, bounded by k1 + 1.
        one = BM25.from_texts(['panic ' * 50, 'other'], b=0.0)
        self.assertAlmostEqual(one.scores('panic')[0], one.idf('panic') * 50 * 2.2 / (50 + 1.2), places=12)

    def test_rrf_rejects_repeats_and_bad_indices(self) -> None:
        with self.assertRaises(ValueError):
            reciprocal_rank_fusion([[0, 1, 0]], n=3)
        with self.assertRaises(ValueError):
            reciprocal_rank_fusion([[0, -1]], n=3)
        with self.assertRaises(ValueError):
            reciprocal_rank_fusion([[0, 3]], n=3)
        np.testing.assert_array_equal(reciprocal_rank_fusion([[], []], n=2), [0.0, 0.0])

    def test_rrf_ties_follow_list_position(self) -> None:
        # Equal dense scores: rank_order lists them by index, so document 0 gets rank 1.
        order = rank_order(np.array([0.5, 0.5, 0.1]))
        fused = reciprocal_rank_fusion([order], n=3, k=60)
        np.testing.assert_allclose(fused, [1 / 61, 1 / 62, 1 / 63])

    def test_mmr_objective(self) -> None:
        vecs = np.vstack([_unit(1, 0, 0), _unit(0.99, 0.14, 0), _unit(0.6, 0, 0.8), _unit(0, 1, 0)])
        rel = np.array([0.9, 0.89, 0.7, 0.3])
        lam = 0.6
        picked = mmr_select(rel, vecs, k=3, lambda_=lam)
        # Re-derive each step by brute force from the definition.
        sims = vecs @ vecs.T
        expected: list[int] = [int(np.argmax(rel))]
        while len(expected) < 3:
            rest = [i for i in range(4) if i not in expected]
            expected.append(max(rest, key=lambda i: lam * rel[i] - (1 - lam) * max(sims[i, j] for j in expected)))
        self.assertEqual(picked, expected)
        # lambda = 0: the first pick is still the most relevant, then the least similar.
        self.assertEqual(mmr_select(np.array([0.1, 0.9, 0.5]), np.eye(3), k=1, lambda_=0.0), [1])

    def test_metrics_edge_cases(self) -> None:
        # A repeated document counts once, so nothing exceeds 1.
        self.assertEqual(M.precision_at_k(['a', 'a'], {'a'}, 2), 0.5)
        self.assertEqual(M.recall_at_k(['a', 'a', 'b'], {'a', 'b'}, 2), 0.5)
        self.assertLessEqual(M.ndcg_at_k(['a', 'a', 'a'], {'a'}, 3), 1.0)
        # The repeat keeps its slot without credit: DCG = 1 + 0 + 1/log2(4), IDCG = 1 + 1/log2(3).
        self.assertAlmostEqual(M.ndcg_at_k(['a', 'a', 'b'], {'a', 'b'}, 3), 1.5 / (1 + 1 / math.log2(3)))
        self.assertEqual(M.reciprocal_rank(['x', 'x', 'a'], {'a'}), 1 / 3)
        # No relevant documents: 0 by convention, never a division by zero.
        for f in (M.recall_at_k, M.hit_rate_at_k, M.ndcg_at_k, M.precision_at_k):
            self.assertEqual(f(['a'], set(), 1), 0.0)
        self.assertEqual(M.reciprocal_rank([], {'a'}), 0.0)
        self.assertEqual(M.mean_reciprocal_rank([]), 0.0)
        self.assertEqual(M.ndcg_at_k([], {'a': 2}, 3), 0.0)
        # Zero grades are not relevant; negative grades are rejected.
        self.assertEqual(M.recall_at_k(['a'], {'a': 0, 'b': 1}, 1), 0.0)
        with self.assertRaises(ValueError):
            M.ndcg_at_k(['a'], {'a': -1}, 1)

    def test_ndcg_discount_uses_log2_rank_plus_one(self) -> None:
        # One relevant document at rank 3: DCG = 1 / log2(4) = 0.5, IDCG = 1.
        self.assertAlmostEqual(M.ndcg_at_k(['x', 'y', 'a'], {'a'}, 3), 0.5)
        self.assertEqual(M.ndcg_at_k(['x', 'y', 'a'], {'a'}, 2), 0.0)


class EmptyAndDegenerateInputTest(unittest.TestCase):
    def test_empty_corpus(self) -> None:
        self.assertEqual(BM25([]).scores('panic').shape, (0,))
        self.assertEqual(TfidfIndex([]).scores('panic').shape, (0,))
        docs, vecs = load_documents({'items': []})
        store = NumpyVectorStore(docs, vecs)
        self.assertEqual(store.similarities(np.ones(768, dtype=np.float32)).shape, (0,))
        self.assertEqual(store.top_k(np.ones(768), 3), [])

        async def embed(texts: list[str]) -> list[list[float]]:
            return [[1.0, 0.0] for _ in texts]

        for strategy in ('dense', 'bm25', 'tfidf', 'weighted', 'rrf'):
            with self.subTest(strategy=strategy):
                r = HybridRetriever(store, RetrieverConfig(strategy=strategy), Embedder(embed_fn=embed))
                self.assertEqual(asyncio.run(r.retrieve('a long enough message about panic')), {'cards': [], 'passages': []})
                self.assertEqual(asyncio.run(r.search('panic attacks at night')), [])

    def test_empty_documents_and_zero_vectors(self) -> None:
        # A document with no indexable words, and an all-zero query vector: no NaN anywhere.
        tfidf = TfidfIndex.from_texts(['', 'panic attack'])
        np.testing.assert_allclose(tfidf.scores('panic'), [0.0, math.sqrt(0.5)], rtol=0, atol=1e-15)  # equal idf for both terms
        bm25 = BM25.from_texts(['', ''])
        np.testing.assert_array_equal(bm25.scores('panic'), [0.0, 0.0])
        store = _store(np.eye(3, dtype=np.float32), ['card', 'passage', 'passage'])
        r = HybridRetriever(store, RetrieverConfig())
        scores = r.score(np.zeros(3, dtype=np.float32), 'panic')
        self.assertTrue(np.isfinite(scores.score).all())
        self.assertEqual(r.select(np.zeros(3, dtype=np.float32), 'panic'), {'cards': [], 'passages': []})
        self.assertEqual(asyncio.run(Embedder(embed_fn=_FakeEmbed()).embed_documents([])).shape[0], 0)
        self.assertEqual(asyncio.run(Embedder(embed_fn=_FakeEmbed()).embed_queries([])).shape[0], 0)

    def test_float32_storage_float64_scoring(self) -> None:
        rng = np.random.default_rng(3)
        v = rng.normal(size=(50, 32)).astype(np.float32)
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        store = _store(v, ['passage'] * 50)
        self.assertEqual(store.vectors.dtype, np.float32)
        q = v[5]
        sims = store.similarities(q)
        self.assertEqual(sims.dtype, np.float64)
        # Each similarity equals an exactly rounded float64 dot product of the float32 values.
        for i in (0, 5, 49):
            self.assertAlmostEqual(sims[i], math.fsum(float(a) * float(b) for a, b in zip(v[i], q)), places=14)


def _kw_docs() -> list[Document]:
    texts = ['panic breathing', 'sleep routine', 'panic attacks at night', 'anger at work', 'grief and loss', 'study plan']
    kinds = ['card', 'card', 'passage', 'passage', 'passage', 'passage']
    return [
        Document(id=f'd{i}', kind=k, title=None, text=t, raw={'id': f'd{i}', 'kind': k, 'title': f'T{i}', 'text': t})  # type: ignore[arg-type]
        for i, (t, k) in enumerate(zip(texts, kinds))
    ]


class RetrieverSelectionTest(unittest.TestCase):
    def test_lexical_strategies_skip_non_matching_documents(self) -> None:
        docs = _kw_docs()
        v = np.tile(_unit(1, 1, 1).astype(np.float32), (len(docs), 1))  # every cosine is 1, every gate passes
        for strategy in ('bm25', 'tfidf'):
            with self.subTest(strategy=strategy):
                r = HybridRetriever(NumpyVectorStore(docs, v), RetrieverConfig(strategy=strategy, max_passages=4))
                hits = r.select(_unit(1, 1, 1), 'panic')
                self.assertEqual([h['it']['id'] for h in hits['cards']], ['d0'])
                self.assertEqual([h['it']['id'] for h in hits['passages']], ['d2'])
                none = r.select(_unit(1, 1, 1), 'zebra')
                self.assertEqual(none, {'cards': [], 'passages': []})

    def test_mmr_starts_from_the_top_ranked_passage(self) -> None:
        # Passage 3 has the best cosine but passage 2 wins on the weighted score (keyword bonus);
        # MMR must keep the retriever's top passage first and then diversify.
        docs = _kw_docs()
        v = np.vstack([_unit(0, 0, 1), _unit(0, 0, 1), _unit(1, 0.3, 0), _unit(1, 0.32, 0), _unit(0.6, 0.8, 0), _unit(0, 0, 1)]).astype(np.float32)
        cfg = RetrieverConfig(thresholds={'card': 0.99, 'secondCardWithin': 0.05, 'passage': 0.1}, max_passages=2, mmr=True, mmr_lambda=0.5)
        r = HybridRetriever(NumpyVectorStore(docs, v), cfg)
        q = _unit(1, 0.33, 0)
        ranked = [h['it']['id'] for h in r.rank(q, 'panic attacks') if h['it']['kind'] == 'passage']
        self.assertEqual(ranked[:2], ['d2', 'd3'])
        picked = [h['it']['id'] for h in r.select(q, 'panic attacks')['passages']]
        self.assertEqual(picked, ['d2', 'd4'])  # d3 is a near-duplicate of d2

    def test_knowledge_thresholds_are_live_and_isolated(self) -> None:
        from saathi import knowledge as K
        from saathi.rag import DEFAULT_THRESHOLDS

        self.assertIsNot(K.THRESHOLDS, DEFAULT_THRESHOLDS)
        self.assertEqual(K.THRESHOLDS, {'card': 0.36, 'secondCardWithin': 0.05, 'passage': 0.45})
        self.assertEqual(RetrieverConfig().thresholds, DEFAULT_THRESHOLDS)
        if K.load_index() is None:
            self.skipTest('knowledge index not usable')
        r = K.get_retriever()
        assert r is not None
        self.assertIs(r.config.thresholds, K.THRESHOLDS)
        q = r.store.vectors[0]  # a card's own vector: cosine 1 with itself
        self.assertTrue(r.select(q, '')['cards'])
        saved = dict(K.THRESHOLDS)
        try:
            K.THRESHOLDS['card'] = 9.0
            self.assertEqual(r.select(q, '')['cards'], [])
            self.assertEqual(DEFAULT_THRESHOLDS['card'], 0.36)
        finally:
            K.THRESHOLDS.update(saved)


# ---------- reference note and sessions.find_reference, against git HEAD's code ----------
_OLD_MISSING = object()
_OLD_JS_WS = '\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'


def _old_js_full(value: object) -> str:
    if value is _OLD_MISSING:
        return 'undefined'
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    if isinstance(value, list):
        return ','.join('' if v is None or v is _OLD_MISSING else _old_js_full(v) for v in value)
    if isinstance(value, dict):
        return '[object Object]'
    return str(value)


def _old_card_essentials(text: str) -> str:
    keep = ['How to guide it', 'Things to say', 'Watch out for', 'The six steps', 'TIPP', 'DEAR MAN', 'Common traps', 'Key ideas', 'The worry tree', 'Worry time', 'The panic cycle']
    sections = re.split(r'\n(?=## )', text)
    picked = [s for s in sections if any(s.startswith(f'## {k}') for k in keep)]
    return '\n'.join(picked or sections).strip(_OLD_JS_WS)


def _old_reference_note(hits: dict, companion: str) -> str | None:
    cards, passages = hits['cards'], hits['passages']
    if not cards and not passages:
        return None
    parts = [
        f"[Reference material for {companion}, found automatically, so it may not fit. Use it only if it matches what the person has actually said. The example lines are generic: never bring up topics, people or details from them (such as parents, exams or work) unless the person mentioned them. Don't quote it or mention that you have it, and ask before starting any exercise. Listening and reflecting still come first.]",
    ]
    for c in cards:
        parts.append(f"Technique that may fit: {_old_js_full(c['it'].get('title', _OLD_MISSING))}\n{_old_card_essentials(c['it']['text'])}")
    for p in passages:
        parts.append(f"From the {_old_js_full(p['it'].get('title', _OLD_MISSING))} (a clinician's manual; adapt, don't copy):\n{_old_js_full(p['it'].get('text', _OLD_MISSING))}")
    return '\n\n'.join(parts)


def _old_sources_for(hits: dict) -> list[dict]:
    def present(d: dict) -> dict:
        return {k: v for k, v in d.items() if v is not _OLD_MISSING}

    return [
        *(present({'kind': 'card', 'id': c['it'].get('id', _OLD_MISSING), 'title': c['it'].get('title', _OLD_MISSING)}) for c in hits['cards']),
        *(present({'kind': 'passage', 'title': p['it'].get('title', _OLD_MISSING), 'page': p['it'].get('page', _OLD_MISSING)}) for p in hits['passages']),
    ]


_OLD_SPLIT_WS = re.compile(_OLD_WS + '+')


async def _old_find_reference(text: str, history: list[dict], retrieve, note, sources_for) -> tuple:
    """sessions.find_reference as it was in git HEAD, with its three knowledge calls passed in."""
    words = len(_OLD_SPLIT_WS.split(text))
    if words < 4:
        return None, []
    last_reply = next((m['content'] for m in reversed(history) if m['role'] == 'assistant'), None)
    prev_user = next((m['content'] for m in reversed(history) if m['role'] == 'user'), None)
    query = text
    if words < 12 and last_reply:
        query = f'{last_reply}\n{text}'
    elif words < 25 and prev_user:
        query = f'{prev_user}\n{text}'
    try:
        hits = await retrieve(query)
        sources = sources_for(hits)
    except Exception as err:  # noqa: BLE001
        print('Knowledge search failed:', err, file=sys.stderr)
        return None, []
    try:
        return note(hits), sources
    except Exception as err:  # noqa: BLE001
        print('Knowledge search failed:', err, file=sys.stderr)
        return None, sources


_CARD_TEXT = '# Paced breathing\n\nIntro.\n\n## Why it helps\nBackground.\n## How to guide it\nBreathe out slowly.\u00a0\n## Things to say\n"Let\'s try."\n## References\nA book.\n\u2003'
_ODD_HITS = [
    {'cards': [], 'passages': []},
    {'cards': [{'it': {'id': 'paced-breathing', 'kind': 'card', 'title': 'Paced breathing', 'text': _CARD_TEXT}}], 'passages': []},
    {'cards': [{'it': {'id': 'x', 'kind': 'card', 'text': '  no sections at all \n'}}, {'it': {'kind': 'card', 'title': None, 'text': '## Key ideas\nOne.'}}],
     'passages': [{'it': {'kind': 'passage', 'title': 'CBT-I manual', 'text': 'Stimulus control.', 'page': 12}}]},
    {'cards': [], 'passages': [{'it': {'kind': 'passage', 'page': 3.0}}, {'it': {'kind': 'passage', 'title': ['a', None, 'b'], 'text': None}}]},
    {'cards': [{'it': {'id': 'w', 'title': True, 'text': '\n## TIPP\nCold water.\n## TIPPED\nAlso kept (prefix match).'}}], 'passages': []},
]


class ReferenceNoteTest(unittest.TestCase):
    def test_note_and_sources_are_byte_identical(self) -> None:
        from saathi.config import config
        from saathi.rag import reference_note, sources_for

        for hits in _ODD_HITS:
            with self.subTest(hits=hits):
                self.assertEqual(reference_note(hits), _old_reference_note(hits, config['companionName']))
                self.assertEqual(sources_for(hits), _old_sources_for(hits))
        self.assertEqual(reference_note(_ODD_HITS[1], companion_name='Mitra'), _old_reference_note(_ODD_HITS[1], 'Mitra'))

    def test_identical_on_the_real_index(self) -> None:
        from saathi.config import INDEX_FILE, config
        from saathi.rag import reference_note, sources_for

        if not INDEX_FILE.exists():
            self.skipTest('no knowledge index')
        items = [{k: v for k, v in it.items() if k != 'vec'} for it in read_index(INDEX_FILE)['items']]
        cards = [{'it': it} for it in items if it.get('kind') == 'card']
        passages = [{'it': it} for it in items if it.get('kind') == 'passage']
        for i in range(0, max(len(cards), len(passages))):
            hits = {'cards': cards[i : i + 2], 'passages': passages[i * 7 : i * 7 + 1]}
            self.assertEqual(reference_note(hits), _old_reference_note(hits, config['companionName']))
            self.assertEqual(sources_for(hits), _old_sources_for(hits))


class FindReferenceTest(unittest.TestCase):
    """sessions.find_reference behaves exactly as before: same query, note, sources and failures."""

    HISTORIES = [
        [],
        [{'role': 'assistant', 'content': 'Shall we try paced breathing?'}],
        [{'role': 'user', 'content': 'I cannot sleep before exams'}],
        [{'role': 'user', 'content': 'I cannot sleep before exams'}, {'role': 'assistant', 'content': ''}],
        [{'role': 'user', 'content': 'first'}, {'role': 'assistant', 'content': 'Shall we try?'}, {'role': 'user', 'content': 'second'}],
    ]
    TEXTS = ['ok', 'ok thanks so', 'yes please let us', ' yes let us', 'yes\u00a0please\u2003let us',
             ' '.join(['word'] * 11), ' '.join(['word'] * 12), ' '.join(['word'] * 24), ' '.join(['word'] * 25)]

    def _run(self, hits_for) -> None:
        import contextlib
        import io

        from saathi import knowledge as K
        from saathi import sessions as S

        pipeline = K.get_pipeline()
        saved = pipeline.__dict__.get('hits')
        new_queries: list[str] = []
        old_queries: list[str] = []

        async def new_hits(query: str):
            new_queries.append(query)
            return hits_for(query)

        async def old_hits(query: str):
            old_queries.append(query)
            return hits_for(query)

        pipeline.hits = new_hits  # type: ignore[method-assign]
        try:
            for history in self.HISTORIES:
                for text in self.TEXTS:
                    with self.subTest(text=text, history=history):
                        err_new, err_old = io.StringIO(), io.StringIO()
                        with contextlib.redirect_stderr(err_new):
                            new = asyncio.run(S.find_reference(text, history))
                        with contextlib.redirect_stderr(err_old):
                            old = asyncio.run(_old_find_reference(text, history, old_hits, K.reference_note, K.sources_for))
                        self.assertEqual(new, old)
                        self.assertEqual(err_new.getvalue(), err_old.getvalue())
                        self.assertEqual(new_queries, old_queries)
        finally:
            if saved is None:
                del pipeline.hits
            else:
                pipeline.hits = saved

    def test_hits(self) -> None:
        self._run(lambda q: _ODD_HITS[len(q) % 3])

    def test_search_failure(self) -> None:
        def boom(q: str):
            raise RuntimeError('Embedding failed (500): down')

        self._run(boom)

    def test_note_failure_still_returns_sources(self) -> None:
        bad = {'cards': [{'it': {'id': 'c', 'title': 'No text'}}], 'passages': []}  # card without 'text'
        self._run(lambda q: bad)


if __name__ == '__main__':
    unittest.main()

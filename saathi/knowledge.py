"""Searches the knowledge index (built by ``python -m saathi.kb.ingest``) for technique
cards and manual passages that fit what the person is talking about.

Ranking: meaning (embedding cosine similarity) plus a small keyword (BM25) bonus.
This is the retrieval half of the app's retrieval-augmented generation: the best
hits are added, invisibly, to the person's latest message as reference material.
"""

from __future__ import annotations

import json
import math
import re
import sys
import unicodedata
from collections import Counter
from typing import Any

from .config import INDEX_FILE, config
from .embed import as_query, dot, embed, from_base64

# Tuned against sample messages (see saathi/kb/probe.py). Raise to inject less often.
# Right cards scored 0.37-0.61, small talk under 0.2. Useful passages scored 0.45+.
THRESHOLDS: dict[str, float] = {'card': 0.36, 'secondCardWithin': 0.05, 'passage': 0.45}
KEYWORD_WEIGHT = 0.08

STOP: frozenset[str] = frozenset(
    'a an and are as at be but by for from has have he her his i if in is it its me my of on or our she so that the their them they this to was we were what when which who will with you your not do does did just very really can could would should about into than then there these those been being am im ive dont cant feel feeling like get got'.split(
        ' '
    )
)

_WORD = re.compile(r"[a-z][a-z'-]+")


def tokenize(text: str) -> list[str]:
    """Lower-case words of three or more letters, without stop words."""
    return [w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in STOP]


_MISSING = object()  # stands in for JavaScript's undefined


def _js(value: Any) -> str:
    """A value as a JavaScript template literal would show it (missing -> 'undefined', None -> 'null')."""
    if value is _MISSING:
        return 'undefined'
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    if isinstance(value, list):
        return ','.join('' if v is None or v is _MISSING else _js(v) for v in value)
    if isinstance(value, dict):
        return '[object Object]'
    return str(value)

index: dict[str, Any] | None = None


def load_index() -> dict[str, Any] | None:
    """Loads (or reloads) knowledge/index/index.json. Returns None if there is no usable index."""
    global index
    if not INDEX_FILE.exists():
        index = None
        return None
    raw = json.loads(INDEX_FILE.read_text(encoding='utf-8'))
    if raw.get('embeddingModel') != config.get('embeddingModel'):
        print(
            'Knowledge index was built with a different embedding model. Run `python -m saathi.kb.ingest` again.',
            file=sys.stderr,
        )
        index = None
        return None
    items = []
    for it in raw['items']:
        meta = it.get('meta')
        keywords = meta.get('keywords') if isinstance(meta, dict) else None
        tokens = tokenize(f"{_js(it.get('title', _MISSING))} {'' if keywords is None else _js(keywords)} {_js(it.get('text', _MISSING))}")
        tf = Counter(tokens)
        items.append({**it, 'vec': from_base64(it['vec']), 'tf': tf, 'len': len(tokens)})
    df: Counter[str] = Counter()
    for it in items:
        df.update(it['tf'].keys())
    avg_len = sum(it['len'] for it in items) / (len(items) or 1)
    index = {'items': items, 'df': df, 'avgLen': avg_len, 'sources': raw.get('sources'), 'builtAt': raw.get('builtAt')}
    return index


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


def bm25(item: dict[str, Any], terms: list[str]) -> float:
    """BM25 keyword score of one item for the query terms (k1 = 1.2, b = 0.75)."""
    assert index is not None
    n = len(index['items'])
    df = index['df']
    s = 0.0
    for t in terms:
        f = item['tf'].get(t)
        if not f:
            continue
        idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
        s += (idf * f * 2.2) / (f + 1.2 * (0.25 + 0.75 * (item['len'] / index['avgLen'])))
    return s


async def search(query: str) -> list[dict[str, Any]]:
    """Scores every item for a query. Returns hits ``{'it', 'cos', 'kw', 'score'}``, best first."""
    if not index:
        return []
    [qv] = await embed([as_query(query)])
    terms = list(dict.fromkeys(tokenize(query)))
    scored = [{'it': it, 'cos': dot(qv, it['vec']), 'kw': bm25(it, terms)} for it in index['items']]
    max_kw = max([1e-6, *(s['kw'] for s in scored)])
    for s in scored:
        s['score'] = s['cos'] + KEYWORD_WEIGHT * (s['kw'] / max_kw)
    # sorted() is stable like Array.prototype.sort, also with reverse=True.
    return sorted(scored, key=lambda s: s['score'], reverse=True)


async def retrieve(query: str) -> dict[str, list[dict[str, Any]]]:
    """Up to two cards (the second only if nearly as good as the first) and at most
    one passage, each above its threshold."""
    ranked = await search(query)
    card_hits = [s for s in ranked if s['it'].get('kind') == 'card' and s['score'] >= THRESHOLDS['card']]
    cards = [
        s
        for i, s in enumerate(card_hits)
        if i == 0 or (i == 1 and card_hits[0]['score'] - s['score'] <= THRESHOLDS['secondCardWithin'])
    ]
    passages = [s for s in ranked if s['it'].get('kind') == 'passage' and s['score'] >= THRESHOLDS['passage']][:1]
    return {'cards': cards, 'passages': passages}


_JS_WS = '\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'


def card_essentials(text: str) -> str:
    """Just "How to guide it", "Things to say" and "Watch out for", to keep the note short."""
    keep = ['How to guide it', 'Things to say', 'Watch out for', 'The six steps', 'TIPP', 'DEAR MAN', 'Common traps', 'Key ideas', 'The worry tree', 'Worry time', 'The panic cycle']
    sections = re.split(r'\n(?=## )', text)
    picked = [s for s in sections if any(s.startswith(f'## {k}') for k in keep)]
    return '\n'.join(picked or sections).strip(_JS_WS)


def reference_note(hits: dict[str, list[dict[str, Any]]]) -> str | None:
    """The reference note added (invisibly) to the person's latest message."""
    cards, passages = hits['cards'], hits['passages']
    if not cards and not passages:
        return None
    parts = [
        f"[Reference material for {config['companionName']}, found automatically, so it may not fit. Use it only if it matches what the person has actually said. The example lines are generic: never bring up topics, people or details from them (such as parents, exams or work) unless the person mentioned them. Don't quote it or mention that you have it, and ask before starting any exercise. Listening and reflecting still come first.]",
    ]
    for c in cards:
        parts.append(f"Technique that may fit: {_js(c['it'].get('title', _MISSING))}\n{card_essentials(c['it']['text'])}")
    for p in passages:
        parts.append(f"From the {_js(p['it'].get('title', _MISSING))} (a clinician's manual; adapt, don't copy):\n{_js(p['it'].get('text', _MISSING))}")
    return '\n\n'.join(parts)


def _present(d: dict[str, Any]) -> dict[str, Any]:
    """Drops keys whose value is missing, as JSON.stringify drops undefined ones."""
    return {k: v for k, v in d.items() if v is not _MISSING}


def sources_for(hits: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """What the interface shows under a reply as "drawn from"."""
    return [
        *(_present({'kind': 'card', 'id': c['it'].get('id', _MISSING), 'title': c['it'].get('title', _MISSING)}) for c in hits['cards']),
        *(_present({'kind': 'passage', 'title': p['it'].get('title', _MISSING), 'page': p['it'].get('page', _MISSING)}) for p in hits['passages']),
    ]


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

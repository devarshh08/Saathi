"""Builds the knowledge index: technique cards + passages from manuals and books.

    python -m saathi.kb.ingest

Reads  knowledge/cards/*.md, knowledge/manuals/<source>/*, knowledge/books/**
Writes knowledge/index/index.json
Embeddings already computed for unchanged text are reused, so re-running is quick.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from saathi.config import INDEX_FILE, KNOWLEDGE_DIR, config
from saathi.embed import as_document, embed, from_base64, to_base64
from saathi.kb.extract import chunk_pages, extract_pages, is_useful_passage, js_trim, parse_card

SUPPORTED = {'.pdf', '.epub', '.txt', '.md'}

_LONE_SURROGATE = re.compile('[\ud800-\udfff]')
# JavaScript's $ (without the m flag) is the very end of the string, which is Python's \Z.
_EXTENSION = re.compile(r'\.[^.]+\Z')
_WHEN_IT_HELPS = re.compile(r'## When it helps[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+([\s\S]*?)(\n## |\Z)')


class _Undefined:
    """JavaScript's undefined: falsy, printed as 'undefined', left out of the JSON.
    (None stands for null, which JSON.stringify keeps.)"""

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return 'undefined'


UNDEFINED = _Undefined()


def slug(s: str) -> str:
    """'Thought Record.md' -> 'thought-record'."""
    s = _EXTENSION.sub('', s.lower(), count=1)
    s = re.sub(r'[^a-z0-9]+', '-', s)
    return re.sub(r'^-|-\Z', '', s)


def hash_text(s: str) -> str:
    # Node's hash.update(string) encodes as UTF-8 and turns lone surrogates into U+FFFD.
    data = s.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'replace').encode('utf-8')
    return hashlib.sha1(data).hexdigest()


def _js(value: object) -> str:
    """How a JavaScript template literal prints a value (a missing one becomes 'undefined')."""
    if value is UNDEFINED:
        return 'undefined'
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)


def _read_text(file: Path) -> str:
    # Node decodes invalid UTF-8 as U+FFFD rather than failing.
    return file.read_bytes().decode('utf-8', errors='replace')


def list_files(directory: Path) -> list[Path]:
    """Every supported file under a folder, recursively, in directory order."""
    if not directory.exists():
        return []
    out: list[Path] = []
    with os.scandir(directory) as entries:
        for entry in entries:
            full = directory / entry.name
            if entry.is_dir(follow_symlinks=False):
                out.extend(list_files(full))
            elif Path(entry.name).suffix.lower() in SUPPORTED:
                out.append(full)
    return out


def card_item(file: Path) -> dict | None:
    """One index item for a technique card, or None when it has no front matter."""
    card = parse_card(_read_text(file))
    if not card:
        return None
    meta = card['meta']
    m = _WHEN_IT_HELPS.search(card['body'])
    when_it_helps = js_trim(m.group(1)) if m else ''
    return {
        'id': f'card:{slug(file.name)}',
        'kind': 'card',
        'source': 'cards',
        'title': meta.get('title', UNDEFINED),
        'text': card['body'],
        'meta': meta,
        'embedText': (
            f"{_js(meta.get('title', UNDEFINED))}. Helps when: {_js(meta.get('use_when', UNDEFINED))} "
            f"{when_it_helps} Related: {_js(meta.get('keywords', UNDEFINED))}"
        ),
    }


def _iso_now() -> str:
    """new Date().toISOString(): UTC with milliseconds."""
    now = datetime.now(timezone.utc)
    return now.strftime('%Y-%m-%dT%H:%M:%S.') + f'{now.microsecond // 1000:03d}Z'


def to_json(value: object) -> str:
    """JSON.stringify(value): compact, non-ASCII kept as is, lone surrogates escaped."""
    text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    return _LONE_SURROGATE.sub(lambda m: f'\\u{ord(m.group(0)):04x}', text)


def _strip_undefined(d: dict) -> dict:
    """JSON.stringify leaves out keys whose value is undefined (null is kept)."""
    return {k: v for k, v in d.items() if v is not UNDEFINED}


def _utf16_key(p: Path) -> bytes:
    """Array.prototype.sort() compares strings by UTF-16 code units."""
    return str(p).encode('utf-16-be', 'surrogatepass')


async def main() -> None:
    sources_meta = json.loads(_read_text(KNOWLEDGE_DIR / 'sources.json'))
    items: list[dict] = []
    sources: list[dict] = []

    # Technique cards: one item each.
    card_dir = KNOWLEDGE_DIR / 'cards'
    for file in sorted(list_files(card_dir), key=_utf16_key):
        item = card_item(file)
        if not item:
            print(f'Skipped {file.name}: no front matter.', file=sys.stderr)
            continue
        items.append(item)
    print(f'Cards: {len(items)}')

    # Manuals (one folder per source) and books (any layout).
    docs: list[dict] = []
    manuals_dir = KNOWLEDGE_DIR / 'manuals'
    if manuals_dir.exists():
        with os.scandir(manuals_dir) as entries:
            source_dirs = [e.name for e in entries if e.is_dir(follow_symlinks=False)]
        for name in source_dirs:
            for file in list_files(manuals_dir / name):
                docs.append({'file': file, 'source': name, 'kind': 'manual'})
    for file in list_files(KNOWLEDGE_DIR / 'books'):
        docs.append({'file': file, 'source': f'book-{slug(file.name)}', 'kind': 'book'})

    for doc in docs:
        file: Path = doc['file']
        stem = _EXTENSION.sub('', file.name, count=1)
        meta = sources_meta.get(doc['source'])
        if meta is None:
            meta = {
                'title': stem,
                'short': stem,
                'license': 'Personal copy, private use only' if doc['kind'] == 'book' else 'Unknown, check before sharing',
            }
        print(f'Reading {file.name}... ', end='', flush=True)
        try:
            pages = extract_pages(file)
        except Exception as err:  # noqa: BLE001 - one bad file should not stop the build
            print(f'failed: {err}')
            continue
        chunks = [c for c in chunk_pages(pages) if is_useful_passage(c['text'])]
        # meta.short ?? meta.title
        short = meta.get('short', UNDEFINED)
        title = short if short is not None and short is not UNDEFINED else meta.get('title', UNDEFINED)
        for i, c in enumerate(chunks):
            items.append({
                'id': f"{doc['source']}:{i}",
                'kind': 'passage',
                'source': doc['source'],
                'title': title,
                'page': c['page'],
                'text': c['text'],
                'embedText': c['text'],
            })
        source = {'id': doc['source'], 'kind': doc['kind'], 'file': os.path.relpath(file, KNOWLEDGE_DIR)}
        source.update(meta)
        source['passages'] = len(chunks)
        sources.append(source)
        print(f'{len(pages)} pages, {len(chunks)} passages')

    # Embed, reusing vectors from the previous index where the text hasn't changed.
    cache: dict[str, str] = {}
    if INDEX_FILE.exists():
        old = json.loads(_read_text(INDEX_FILE))
        if old.get('embeddingModel', UNDEFINED) == config.get('embeddingModel', UNDEFINED):
            for it in old['items']:
                cache[it.get('hash')] = it.get('vec', UNDEFINED)
    todo: list[dict] = []
    for it in items:
        it['hash'] = hash_text(f"{_js(config.get('embeddingModel', UNDEFINED))}\n{_js(it['title'])}\n{it['embedText']}")
        if it['hash'] in cache:
            it['vec'] = cache[it['hash']]
        else:
            todo.append(it)
    print(f'Embedding {len(todo)} new items ({len(items) - len(todo)} reused)...')
    started = time.time()
    for i in range(0, len(todo), 16):
        batch = todo[i:i + 16]
        vecs = await embed([as_document(it['embedText'], it['title'] if it['kind'] == 'card' else 'none') for it in batch])
        for j, it in enumerate(batch):
            it['vec'] = to_base64(vecs[j])
        print(f'\r  {min(i + 16, len(todo))}/{len(todo)}', end='', flush=True)
    if todo:
        print(f'  ({math.floor(time.time() - started + 0.5)} s)')

    dims = len(from_base64(items[0]['vec'])) if items else 0
    INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
    index = _strip_undefined({
        'embeddingModel': config.get('embeddingModel', UNDEFINED),
        'dims': dims,
        'builtAt': _iso_now(),
        'sources': sources,
        'items': [_strip_undefined({k: v for k, v in it.items() if k != 'embedText'}) for it in items],
    })
    INDEX_FILE.write_text(to_json(index), encoding='utf-8', newline='\n')
    cards = sum(1 for it in items if it['kind'] == 'card')
    print(f'\nIndex written: {cards} cards, {len(items) - cards} passages from {len(sources)} documents.')
    print('Restart the app to use it.')


def run() -> None:
    # Node always writes UTF-8; do the same so titles print even when output is redirected.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    try:
        asyncio.run(main())
    except Exception as err:  # noqa: BLE001
        print(str(err), file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    run()

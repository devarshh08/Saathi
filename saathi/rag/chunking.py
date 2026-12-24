"""Sentence-aware sliding-window chunking.

Long documents are split into sentences, which are packed greedily into windows of about
``target`` words; a window closes at the sentence that reaches the target, so chunks never end
mid-sentence. The last sentences of each window (about ``overlap`` words) are carried into the
next one, so an idea that spans a boundary appears whole in at least one chunk.

The regular expressions reproduce the original JavaScript implementation, so the knowledge
index comes out the same (JavaScript's ``\\s`` is the fixed set in ``_js.WS``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TypedDict

from ._js import WS, js_trim


class Page(TypedDict):
    """A page of text (a real page for PDFs, a chapter for EPUBs) or a chunk of one."""

    page: int
    text: str


class _Sentence(TypedDict):
    page: int
    text: str
    words: int


_HYPHEN_BREAK = re.compile(r'([A-Za-z0-9_])-\n([A-Za-z0-9_])')
_NEWLINE = re.compile(r'[ \t]*\n[ \t]*')
_MULTI_WS = re.compile(rf'{WS}{{2,}}')
_WS_RUN = re.compile(rf'{WS}+')
# A sentence ends at . ! or ? (optionally followed by a closing quote or bracket)
# and the next one starts with a capital letter, a quote or a bracket. Python's
# look-behind must have a fixed width, hence the two alternatives.
_SENTENCE_SPLIT = re.compile(rf'(?:(?<=[.!?])|(?<=[.!?]["\u201d\u2019)])){WS}+(?=[A-Z"\u201c\u2018(])')


def word_count(text: str) -> int:
    """Words as JavaScript's ``text.split(/\\s+/).length`` counts them."""
    return len(_WS_RUN.split(text))


@dataclass(frozen=True)
class SentenceWindowChunker:
    """Packs sentences into ~``target``-word chunks with ~``overlap`` words carried over.

    Sentences longer than ``2 * target`` words are skipped (tables or garbled text), and a final
    partial window is kept only if it has more than ``min_tail`` words.
    """

    target: int = 220
    overlap: int = 40
    min_tail: int = 60

    def sentences(self, pages: list[Page]) -> list[_Sentence]:
        """Normalises whitespace, re-joins hyphenated line breaks and splits into sentences."""
        out: list[_Sentence] = []
        for p in pages:
            flat = _HYPHEN_BREAK.sub(r'\1\2', p['text'])  # re-join hyphenated words
            flat = _NEWLINE.sub(' ', flat)
            flat = js_trim(_MULTI_WS.sub(' ', flat))
            for s in _SENTENCE_SPLIT.split(flat):
                t = js_trim(s)
                if t:
                    out.append({'page': p['page'], 'text': t, 'words': word_count(t)})
        return out

    def chunk(self, pages: list[Page]) -> list[Page]:
        """Splits pages into chunks; each chunk carries the page its first sentence came from."""
        chunks: list[Page] = []
        cur: list[_Sentence] = []
        words = 0

        def flush() -> None:
            nonlocal cur, words
            if not cur:
                return
            chunks.append({'page': cur[0]['page'], 'text': ' '.join(s['text'] for s in cur)})
            # Carry the last sentences over so ideas that span a boundary aren't cut in half.
            keep: list[_Sentence] = []
            kw = 0
            i = len(cur) - 1
            while i >= 0 and kw < self.overlap:
                keep.insert(0, cur[i])
                kw += cur[i]['words']
                i -= 1
            cur = keep if kw < words else []
            words = sum(s['words'] for s in cur)

        for s in self.sentences(pages):
            if s['words'] > self.target * 2:
                continue  # tables or garbled text
            cur.append(s)
            words += s['words']
            if words >= self.target:
                flush()
        if words > self.min_tail:
            flush()
        return chunks


def chunk_pages(pages: list[Page], target: int = 220, overlap: int = 40) -> list[Page]:
    """Splits pages into ~220-word passages that end on sentence boundaries, with a little overlap."""
    return SentenceWindowChunker(target=target, overlap=overlap).chunk(pages)

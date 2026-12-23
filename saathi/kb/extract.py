"""Turns PDFs, EPUBs and text files into clean pages of text.

The regular expressions mirror the original JavaScript exactly, so the index
comes out the same. Two details matter for that:

* JavaScript's ``\\s`` and ``trim()`` know a fixed set of whitespace characters
  (``WS`` below), slightly different from Python's Unicode-wide ``\\s``.
* JavaScript's ``\\d``, ``\\w`` and ``\\b`` are ASCII-only (without the ``u`` flag),
  so they are written as ``[0-9]``, ``[A-Za-z0-9_]`` or used with ``re.ASCII``.
"""

from __future__ import annotations

import logging
import posixpath
import re
import unicodedata
import zipfile
from pathlib import Path
from urllib.parse import unquote

from pypdf import PdfReader

# The characters JavaScript's \s matches (and trim() removes).
WS = '\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'
_WS_CHARS = '\t\n\v\f\r \u00a0\u1680' + ''.join(chr(c) for c in range(0x2000, 0x200B)) + '\u2028\u2029\u202f\u205f\u3000\ufeff'
_S = f'[{WS}]'

Page = dict  # {'page': int, 'text': str}

# JavaScript's /i flag (without /u) only folds case between ASCII letters for these
# ASCII patterns; Python's Unicode re.I would also let e.g. U+017F match 's'.
_JS_I = re.I | re.ASCII


def js_trim(s: str) -> str:
    """String.prototype.trim(): strips exactly JavaScript's whitespace set."""
    return s.strip(_WS_CHARS)


def _utf16_len(s: str) -> int:
    """JavaScript string length (UTF-16 code units)."""
    return len(s.encode('utf-16-le', 'surrogatepass')) // 2


def _count(pattern: re.Pattern[str], text: str) -> int:
    return sum(1 for _ in pattern.finditer(text))


def extract_pages(file: str | Path) -> list[Page] | None:
    """Returns [{'page', 'text'}]. Pages are real pages for PDFs and chapters for EPUBs."""
    file = Path(file)
    ext = file.suffix.lower()
    if ext == '.pdf':
        return _extract_pdf(file)
    if ext == '.epub':
        return _extract_epub(file)
    if ext in ('.txt', '.md'):
        return [{'page': 1, 'text': file.read_bytes().decode('utf-8', errors='replace')}]
    return None


def _extract_pdf(file: Path) -> list[Page]:
    # Quiet, like pdf.js with verbosity 0: pypdf logs warnings about odd but readable files.
    logging.getLogger('pypdf').setLevel(logging.ERROR)
    reader = PdfReader(file)
    pages = []
    for n, page in enumerate(reader.pages, start=1):
        pages.append({'page': n, 'text': page.extract_text() or ''})
    return _remove_repeated_lines(pages)


_HTML_SUBS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r'<(script|style)[\s\S]*?</\1>', _JS_I), ''),
    (re.compile(r'</(p|div|h[0-9]|li|br|tr)>', _JS_I), '\n'),
    (re.compile(rf'<br{_S}*/?>', _JS_I), '\n'),
    (re.compile(r'<[^>]+>'), ' '),
    (re.compile(r'&nbsp;'), ' '),
    (re.compile(r'&amp;'), '&'),
    (re.compile(r'&lt;'), '<'),
    (re.compile(r'&gt;'), '>'),
    (re.compile(r'&quot;'), '"'),
    (re.compile(r"&#39;|&rsquo;|&lsquo;"), "'"),
    (re.compile(r'&ldquo;|&rdquo;'), '"'),
    (re.compile(r'&mdash;'), '\u2014'),
]
_NUMERIC_ENTITY = re.compile(r'&#([0-9]+);')


def _html_to_text(html: str) -> str:
    """Strips tags and decodes the common entities, in the same order as the original."""
    for pattern, repl in _HTML_SUBS:
        html = pattern.sub(repl, html)
    text = _NUMERIC_ENTITY.sub(lambda m: chr(int(m.group(1))), html)
    return _join_surrogates(text)


def _join_surrogates(text: str) -> str:
    """In JavaScript, '&#55357;&#56832;' gives a real surrogate pair (one emoji).
    Python keeps two lone surrogates, so join adjacent pairs the same way."""
    if not _SURROGATE.search(text):
        return text
    return text.encode('utf-16-le', 'surrogatepass').decode('utf-16-le', 'surrogatepass')


_SURROGATE = re.compile('[\ud800-\udfff]')


def _decode_uri_component(s: str) -> str:
    """decodeURIComponent: raises on malformed escapes instead of guessing."""
    if re.search(r'%(?![0-9A-Fa-f]{2})', s):
        raise ValueError('URI malformed')
    return unquote(s, encoding='utf-8', errors='strict')


def _posix_join(*parts: str) -> str:
    """Node's path.posix.join: joins the non-empty parts and normalises the result."""
    joined = '/'.join(p for p in parts if p)
    if not joined:
        return '.'
    out = posixpath.normpath(joined)
    if out.startswith('//'):
        out = '/' + out.lstrip('/')
    if joined.endswith('/') and not out.endswith('/'):
        out += '/'
    return out


def _extract_epub(file: Path) -> list[Page]:
    with zipfile.ZipFile(file) as zf:
        names = set(zf.namelist())

        def read(p: str) -> str:
            p = p.replace('\\', '/')
            if p not in names:
                return ''
            return zf.read(p).decode('utf-8', errors='replace')

        container = read('META-INF/container.xml')
        m = re.search(r'full-path="([^"]+)"', container)
        if not m:
            return []
        opf_path = m.group(1)
        opf = read(opf_path)
        base = posixpath.dirname(opf_path) or '.'
        manifest: dict[str, str] = {}
        for item in re.finditer(r'<item\b[^>]*>', opf, re.ASCII):
            id_m = re.search(r'\bid="([^"]+)"', item.group(0), re.ASCII)
            href_m = re.search(r'\bhref="([^"]+)"', item.group(0), re.ASCII)
            if id_m and href_m:
                manifest[id_m.group(1)] = _posix_join('' if base == '.' else base, _decode_uri_component(href_m.group(1)))
        spine = [manifest.get(m.group(1)) for m in re.finditer(r'<itemref\b[^>]*idref="([^"]+)"', opf, re.ASCII)]
        spine = [href for href in spine if href]
        return [{'page': i + 1, 'text': _html_to_text(read(href) or '')} for i, href in enumerate(spine)]


_DIGITS = re.compile(r'[0-9]+')
_PAGE_NUMBER = re.compile(rf'{_S}*[0-9]{{1,4}}{_S}*')


def _remove_repeated_lines(pages: list[Page]) -> list[Page]:
    """Drops running headers and footers: lines that repeat on many pages."""
    if len(pages) < 5:
        return pages

    def key(line: str) -> str:
        return _DIGITS.sub('#', js_trim(line).lower())

    counts: dict[str, int] = {}
    for p in pages:
        for k in {key(line) for line in p['text'].split('\n')}:
            if k:
                counts[k] = counts.get(k, 0) + 1
    limit = max(3, len(pages) * 0.3)
    return [
        {
            'page': p['page'],
            'text': '\n'.join(
                line
                for line in p['text'].split('\n')
                if counts.get(key(line), 0) < limit and not _PAGE_NUMBER.fullmatch(line)
            ),
        }
        for p in pages
    ]


_HYPHEN_BREAK = re.compile(r'([A-Za-z0-9_])-\n([A-Za-z0-9_])')
_NEWLINE = re.compile(r'[ \t]*\n[ \t]*')
_MULTI_WS = re.compile(rf'{_S}{{2,}}')
_WS_RUN = re.compile(rf'{_S}+')
# A sentence ends at . ! or ? (optionally followed by a closing quote or bracket)
# and the next one starts with a capital letter, a quote or a bracket. Python's
# look-behind must have a fixed width, hence the two alternatives.
_SENTENCE_SPLIT = re.compile(rf'(?:(?<=[.!?])|(?<=[.!?]["\u201d\u2019)])){_S}+(?=[A-Z"\u201c\u2018(])')


def chunk_pages(pages: list[Page], target: int = 220, overlap: int = 40) -> list[Page]:
    """Splits pages into ~220-word passages that end on sentence boundaries, with a little overlap."""
    sentences: list[dict] = []
    for p in pages:
        flat = _HYPHEN_BREAK.sub(r'\1\2', p['text'])  # re-join hyphenated words
        flat = _NEWLINE.sub(' ', flat)
        flat = js_trim(_MULTI_WS.sub(' ', flat))
        for s in _SENTENCE_SPLIT.split(flat):
            t = js_trim(s)
            if t:
                sentences.append({'page': p['page'], 'text': t, 'words': len(_WS_RUN.split(t))})

    chunks: list[Page] = []
    cur: list[dict] = []
    words = 0

    def flush() -> None:
        nonlocal cur, words
        if not cur:
            return
        chunks.append({'page': cur[0]['page'], 'text': ' '.join(s['text'] for s in cur)})
        # Carry the last sentences over so ideas that span a boundary aren't cut in half.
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
            continue  # tables or garbled text
        cur.append(s)
        words += s['words']
        if words >= target:
            flush()
    if words > 60:
        flush()
    return chunks


_TOC = re.compile(r'\.{4,}|(?:\. ){4,}')
_YEAR = re.compile(r'\(?(?:19|20)[0-9]{2}[a-z]?\)?[.,;]')
_CITATION = re.compile(r'\b(?:doi|et al\.)', _JS_I)
_TICK_BOXES = re.compile(r'[\u25a1\u2610\u00a3\u25a0]')
_QUESTIONNAIRE = re.compile(r'not at all several days|PHQ-9|GAD-7', _JS_I)
_TIMED_STEP = re.compile(rf'\([0-9]+{_S}*-{_S}*[0-9]+{_S}*mins?\)', _JS_I)


def is_useful_passage(text: str) -> bool:
    """Rejects tables of contents, reference lists and garbled text."""
    if len(_WS_RUN.split(text)) < 50:
        return False
    letters = sum(1 for c in text if unicodedata.category(c).startswith('L'))
    if letters / _utf16_len(text) < 0.65:
        return False
    if _count(_TOC, text) >= 3:
        return False  # table of contents
    years = _count(_YEAR, text)
    if years >= 6:
        return False  # reference list
    if _CITATION.search(text) and years >= 3:
        return False
    # Worksheets, questionnaires and session checklists.
    if _count(_TICK_BOXES, text) >= 3:
        return False
    if _QUESTIONNAIRE.search(text):
        return False
    if _count(_TIMED_STEP, text) >= 2:
        return False
    return True


_FRONT_MATTER = re.compile(r'---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)\Z')
_META_LINE = re.compile(rf'([A-Za-z0-9_]+):{_S}*([^\n\r\u2028\u2029]*)')


def parse_card(raw: str) -> dict | None:
    """Parses a technique card: "---" front matter, then Markdown. Returns {'meta', 'body'}."""
    m = _FRONT_MATTER.match(raw)
    if not m:
        return None
    meta: dict[str, str] = {}
    for line in re.split(r'\r?\n', m.group(1)):
        kv = _META_LINE.fullmatch(line)
        if kv:
            meta[kv.group(1)] = js_trim(kv.group(2))
    return {'meta': meta, 'body': js_trim(m.group(2))}

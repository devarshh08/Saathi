"""The case file: plain Markdown files in therapist-data/ that you can open and read.

  profile.md            who you are, goals, patterns, what helps (rewritten after each session)
  profile.previous.md   the version before the last rewrite, in case something got lost
  homework.md           things you agreed to try, as a checklist
  mood.csv              mood at the start and end of each session
  sessions/<id>.md      full transcript of each session
  notes/<id>.md         the companion's notes on each session

The file formats are exactly the ones the JavaScript version wrote, so an existing
case file keeps working. The regular expressions below spell out JavaScript's rules
for ``^``, ``$``, ``.``, ``\\s`` and ``trim()`` so that edge cases match too.
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR
from .errors import HttpError

# ---------- JavaScript text rules ----------

# What JavaScript's \s and String.prototype.trim() treat as white space.
JS_WS = '\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'
WS = r'[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]'
# JavaScript line terminators: '.' never matches them, and with the m flag ^ and $ match next to them.
DOT = r'[^\n\r\u2028\u2029]'
BOL = r'(?:\A|(?<=[\n\r\u2028\u2029]))'
EOL = r'(?=[\n\r\u2028\u2029]|\Z)'
_LONE_SURROGATE = re.compile('[\ud800-\udfff]')


def js_trim(text: str) -> str:
    """String.prototype.trim()."""
    return text.strip(JS_WS)


def js_len(text: str) -> int:
    """String length as JavaScript counts it (UTF-16 code units)."""
    return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)


def _read(path: Path) -> str:
    # newline='' keeps \r\n as it is, like fs.readFile; bad bytes become U+FFFD as in Node.
    with open(path, encoding='utf-8', errors='replace', newline='') as f:
        return f.read()


def _encodable(text: str) -> str:
    # Node writes a lone surrogate (possible in JSON input) as U+FFFD.
    return _LONE_SURROGATE.sub('\ufffd', text)


def _write(path: Path, text: str) -> None:
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(_encodable(text))


def _append(path: Path, text: str) -> None:
    with open(path, 'a', encoding='utf-8', newline='\n') as f:
        f.write(_encodable(text))


# ---------- the data folder ----------

# The data folder can change while the app runs (the desktop app lets you choose or move it),
# so every path is worked out from the current folder rather than fixed at start-up.
_data_dir: Path = Path(DATA_DIR)


def get_data_dir() -> Path:
    return _data_dir


def set_data_dir(dir: str | os.PathLike[str]) -> None:
    global _data_dir
    _data_dir = Path(os.path.abspath(dir))


def _sessions_dir() -> Path:
    return _data_dir / 'sessions'


def _notes_dir() -> Path:
    return _data_dir / 'notes'


def _profile_file() -> Path:
    return _data_dir / 'profile.md'


def _profile_prev_file() -> Path:
    return _data_dir / 'profile.previous.md'


def _homework_file() -> Path:
    return _data_dir / 'homework.md'


def _mood_file() -> Path:
    return _data_dir / 'mood.csv'


PROFILE_HEADINGS: list[str] = [
    'About',
    'What brings them here',
    'Goals',
    'Patterns noticed',
    'What helps',
    "What doesn't help",
    'Important history',
    'Safety notes',
]

PROFILE_TEMPLATE: str = '# Profile\n\n' + '\n'.join(
    f"## {h}\n{'None recorded.' if h == 'Safety notes' else 'Not known yet.'}\n" for h in PROFILE_HEADINGS
)

DATA_README = """# Your case file

Everything the companion knows about you lives in this folder, as plain text you can read and edit.

- profile.md: who you are, your goals, patterns, what helps. Updated after every session.
- profile.previous.md: the profile before the last update.
- homework.md: things you agreed to try between sessions.
- mood.csv: your mood at the start and end of each session.
- sessions/: full transcripts.
- notes/: the companion's notes after each session.

Nothing here leaves your computer. To start over, delete this folder.
"""


def ensure_case_file() -> None:
    """Creates the folder layout and starter files that don't exist yet."""
    for d in (_data_dir, _sessions_dir(), _notes_dir()):
        d.mkdir(parents=True, exist_ok=True)
    if not _profile_file().exists():
        _write(_profile_file(), PROFILE_TEMPLATE)
    if not _homework_file().exists():
        _write(_homework_file(), '# Homework\n\nThings you agreed to try between sessions.\n\n')
    if not _mood_file().exists():
        _write(_mood_file(), 'session,date,mood_start,mood_end\n')
    readme = _data_dir / 'README.md'
    if not readme.exists():
        _write(readme, DATA_README)


# ---------- dates and ids ----------

# Month names as toLocaleDateString('en-IN', {month: 'short'}) writes them (note "Sept").
_MONTHS_EN_IN = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sept', 'Oct', 'Nov', 'Dec']


def _pad(n: int) -> str:
    return str(n).zfill(2)


def fmt_time(d: datetime) -> str:
    """'09:05' in local time."""
    return f'{_pad(d.hour)}:{_pad(d.minute)}'


def fmt_date(d: datetime) -> str:
    """'16 Dec 2026', as d.toLocaleDateString('en-IN', {day: 'numeric', month: 'short', year: 'numeric'})."""
    return f'{d.day} {_MONTHS_EN_IN[d.month - 1]} {d.year}'


ID_RE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{4}(-[0-9]+)?')


def valid_id(id: Any) -> bool:
    return isinstance(id, str) and ID_RE.fullmatch(id) is not None


def _base_id(d: datetime) -> str:
    return f'{d.year}-{_pad(d.month)}-{_pad(d.day)}_{_pad(d.hour)}{_pad(d.minute)}'


def date_from_id(id: str) -> datetime:
    """The local date and time a session id stands for.

    Like JavaScript's ``new Date(y, m - 1, d, h, min)``, out-of-range parts roll over
    (month 13 is January of the next year) and years 0-99 mean 1900-1999.
    """
    day, time = id.split('_')[:2]
    y, m, d = (int(x) for x in day.split('-')[:3])
    if 0 <= y <= 99:
        y += 1900
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return datetime(y, m, 1) + timedelta(days=d - 1, hours=int(time[0:2]), minutes=int(time[2:4]))


def iso_utc(d: datetime) -> str:
    """Date.prototype.toISOString() for a local (naive) or aware datetime."""
    try:
        u = d.astimezone(timezone.utc)
    except (OverflowError, OSError, ValueError):
        # Windows can't look up local time before 1970: use today's offset from UTC.
        offset = datetime.now().astimezone().utcoffset() or timedelta(0)
        u = (d.replace(tzinfo=None) - offset).replace(tzinfo=timezone.utc)
    return f'{u.year:04d}-{u.month:02d}-{u.day:02d}T{u.hour:02d}:{u.minute:02d}:{u.second:02d}.{u.microsecond // 1000:03d}Z'


def _session_path(id: str) -> Path:
    if not valid_id(id):
        raise HttpError(404, 'Unknown session.')
    return _sessions_dir() / f'{id}.md'


def _notes_path(id: str) -> Path:
    if not valid_id(id):
        raise HttpError(404, 'Unknown session.')
    return _notes_dir() / f'{id}.md'


# ---------- sessions ----------

LABELS = {'assistant': 'Companion', 'user': 'You', 'safety': 'Safety note'}
ROLES = {'Companion': 'assistant', 'You': 'user', 'Safety note': 'safety'}
ENTRY_RE = re.compile(BOL + r'### (Companion|You|Safety note) \(([0-9]{2}:[0-9]{2})\)[ \t]*' + EOL)
_MOOD_START_RE = re.compile(BOL + r'Mood at start: ([0-9]+)/10')
_MOOD_END_RE = re.compile(BOL + r'Mood at end: ([0-9]+)/10')
_MOOD_END_LINE = re.compile(BOL + r'Mood at end: ' + DOT + '*' + EOL)

# A message that itself contains "### You (10:00)" must not split the transcript.
_ESCAPE_RE = re.compile(BOL + '###')
_UNESCAPE_RE = re.compile(BOL + r'\\###')


def _escape_body(t: str) -> str:
    return _ESCAPE_RE.sub(r'\\###', t)


def _unescape_body(t: str) -> str:
    return _UNESCAPE_RE.sub('###', t)


def create_session(mood_start: int | None) -> str:
    """Starts a new transcript file and returns its id ('2026-12-16_1440', or with '-2' if taken)."""
    now = datetime.now()
    id = _base_id(now)
    n = 2
    while _session_path(id).exists():
        id = f'{_base_id(now)}-{n}'
        n += 1
    mood = f'{mood_start}/10' if mood_start else 'not given'
    _write(_session_path(id), f'# Session on {fmt_date(now)} at {fmt_time(now)}\n\nMood at start: {mood}\n')
    return id


def append_entry(id: str, role: str, text: str, when: datetime | None = None) -> None:
    when = when or datetime.now()
    _append(_session_path(id), f'\n### {LABELS[role]} ({fmt_time(when)})\n\n{_escape_body(js_trim(text))}\n')


def append_mood_end(id: str, mood: int) -> None:
    _append(_session_path(id), f'\nMood at end: {mood}/10\n')


def session_exists(id: Any) -> bool:
    return valid_id(id) and _session_path(id).exists()


def read_session(id: str) -> dict[str, Any]:
    """The transcript as {id, date, moodStart, moodEnd, entries: [{role, time, text}], hasNotes}."""
    raw = _read(_session_path(id))

    def num(rx: re.Pattern[str]) -> int | None:
        m = rx.search(raw)
        return int(m.group(1)) if m else None

    marks = [
        {'label': m.group(1), 'time': m.group(2), 'start': m.start(), 'bodyStart': m.end()}
        for m in ENTRY_RE.finditer(raw)
    ]
    entries = []
    for i, mk in enumerate(marks):
        end = marks[i + 1]['start'] if i + 1 < len(marks) else len(raw)
        body = _MOOD_END_LINE.sub('', raw[mk['bodyStart'] : end], count=1)
        entries.append({'role': ROLES[mk['label']], 'time': mk['time'], 'text': js_trim(_unescape_body(body))})
    return {
        'id': id,
        'date': iso_utc(date_from_id(id)),
        'moodStart': num(_MOOD_START_RE),
        'moodEnd': num(_MOOD_END_RE),
        'entries': entries,
        'hasNotes': _notes_path(id).exists(),
    }


def delete_session(id: str) -> None:
    _session_path(id).unlink(missing_ok=True)


def list_session_ids() -> list[str]:
    """Session ids, newest first."""
    files = os.listdir(_sessions_dir())
    ids = [f[:-3] for f in files if f.endswith('.md')]
    return sorted((i for i in ids if valid_id(i)), reverse=True)


def list_sessions() -> list[dict[str, Any]]:
    """One summary per session for the case-file screen, newest first."""
    out = []
    for id in list_session_ids():
        s = read_session(id)
        notes = read_notes(id) if s['hasNotes'] else None
        out.append(
            {
                'id': id,
                'date': s['date'],
                'moodStart': s['moodStart'],
                'moodEnd': s['moodEnd'],
                'hasNotes': s['hasNotes'],
                'userTurns': sum(1 for e in s['entries'] if e['role'] == 'user'),
                'brief': extract_section(notes, 'In brief') if notes else None,
            }
        )
    return out


# ---------- notes ----------


def write_notes(id: str, markdown: str) -> None:
    _write(_notes_path(id), js_trim(markdown) + '\n')


def read_notes(id: str) -> str | None:
    p = _notes_path(id)
    return _read(p) if p.exists() else None


def latest_notes(except_id: str | None = None) -> dict[str, str] | None:
    """Notes from the most recent finished session, optionally skipping one id: {id, notes}."""
    for id in list_session_ids():
        if id == except_id:
            continue
        notes = read_notes(id)
        if notes:
            return {'id': id, 'notes': notes}
    return None


_NEWLINE = re.compile(r'\r?\n')
_H2 = re.compile(r'##' + WS)
_H2_PREFIX = re.compile(r'\A##' + WS + '+')
_H1_OR_H2 = re.compile(r'##?' + WS)


def extract_section(md: str, heading: str) -> str | None:
    """Text under "## heading" up to the next "## "."""
    lines = _NEWLINE.split(md)
    want = heading.lower()
    start = next(
        (i for i, l in enumerate(lines) if _H2.match(l) and js_trim(_H2_PREFIX.sub('', l, count=1)).lower() == want),
        -1,
    )
    if start < 0:
        return None
    out = []
    for line in lines[start + 1 :]:
        if _H1_OR_H2.match(line):
            break
        out.append(line)
    return js_trim('\n'.join(out)) or None


# ---------- profile ----------


def read_profile() -> str:
    return _read(_profile_file())


def write_profile(markdown: str) -> None:
    """Saves a new profile, keeping the old one as profile.previous.md."""
    shutil.copyfile(_profile_file(), _profile_prev_file())
    _write(_profile_file(), js_trim(markdown) + '\n')


# ---------- homework ----------

HW_RE = re.compile(r'- \[( |x|X)\] (' + DOT + '*)')


def read_homework() -> list[dict[str, Any]]:
    """Checklist items as {line, done, text}; line is the 0-based line number in homework.md."""
    raw = _read(_homework_file())
    items = []
    for i, line in enumerate(_NEWLINE.split(raw)):
        m = HW_RE.fullmatch(line)
        if m:
            items.append({'line': i, 'done': m.group(1) != ' ', 'text': m.group(2)})
    return items


def add_homework(items: list[str], from_label: str) -> None:
    if not items:
        return
    raw = _read(_homework_file())
    if not raw.endswith('\n'):
        raw += '\n'
    raw += '\n'.join(f'- [ ] {t} (from {from_label})' for t in items) + '\n'
    _write(_homework_file(), raw)


def _js_integer(v: Any) -> int | None:
    """v as an int if Number.isInteger(v) would be true, else None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def set_homework_done(line: Any, done: bool) -> None:
    """Ticks or unticks the checklist item on that line of homework.md."""
    lines = _NEWLINE.split(_read(_homework_file()))
    n = _js_integer(line)
    m = HW_RE.fullmatch(lines[n]) if n is not None and 0 <= n < len(lines) else None
    if not m:
        raise HttpError(404, 'That homework item no longer exists.')
    lines[n] = f"- [{'x' if done else ' '}] {m.group(2)}"
    _write(_homework_file(), '\n'.join(lines))


# ---------- mood ----------


def append_mood(id: str, start: int | None, end: int | None) -> None:
    day = id[:10]
    _append(_mood_file(), f"{id},{day},{'' if start is None else start},{'' if end is None else end}\n")

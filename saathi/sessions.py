"""Conversation logic: builds what the model sees, streams replies, and writes
notes, homework and the profile when a session ends.

Streaming contract: ``opening()`` and ``reply()`` are coroutines that do every check that can
fail with a 4xx answer (unknown session, already ended, still busy) before anything is sent,
then return an async generator of the events the interface reads as NDJSON:

  {type: "safety", level, resources}  {type: "sources", items}  {type: "token", text}
  {type: "replace", text}  {type: "done", text}  {type: "error", message}

The generator holds the session's busy flag and releases it when it finishes or is closed.
"""

from __future__ import annotations

import math
import re
import sys
import traceback
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, AsyncIterator

from . import casefile as cf
from . import knowledge as K
from . import prompts as P
from .casefile import BOL, DOT, WS, js_len, js_trim
from .config import config
from .errors import HttpError
from .ollama import chat, clean_reply, stream_chat
from .safety import assess


@dataclass
class LiveSession:
    """A session that is open in memory: the conversation the model sees, and a busy flag."""

    id: str
    mood_start: int | None
    messages: list[dict[str, str]] = field(default_factory=list)
    busy: bool = False


live: dict[str, LiveSession] = {}  # session id -> LiveSession


def reset_live() -> None:
    """Forget in-memory sessions (after switching to another data folder)."""
    live.clear()


def any_busy() -> bool:
    """True while a reply or session notes are being written."""
    return any(s.busy for s in live.values())


async def get_live(id: str) -> LiveSession:
    if id in live:
        return live[id]
    if not cf.session_exists(id):
        raise HttpError(404, 'Unknown session.')
    s = cf.read_session(id)
    if s['hasNotes']:
        raise HttpError(409, 'This session has already ended.')
    st = LiveSession(
        id=id,
        mood_start=s['moodStart'],
        messages=[{'role': e['role'], 'content': e['text']} for e in s['entries'] if e['role'] != 'safety'],
    )
    live[id] = st
    return st


def remove_abandoned() -> None:
    """Sessions that were never used (no message from the person) are removed."""
    for id in cf.list_session_ids():
        st = live.get(id)
        if st and st.busy:
            continue
        s = cf.read_session(id)
        if not s['hasNotes'] and not any(e['role'] == 'user' for e in s['entries']):
            cf.delete_session(id)
            live.pop(id, None)


async def start_session(mood_start: int | None) -> str:
    remove_abandoned()
    id = cf.create_session(mood_start)
    live[id] = LiveSession(id=id, mood_start=mood_start)
    return id


async def open_session() -> dict[str, str] | None:
    """The latest session that has messages but no notes yet: {id, date}."""
    for id in cf.list_session_ids():
        s = cf.read_session(id)
        if s['hasNotes']:
            return None
        if any(e['role'] == 'user' for e in s['entries']):
            return {'id': id, 'date': s['date']}
    return None


def build_context(st: LiveSession) -> dict[str, Any]:
    """{firstSession, text}: the case-file block for the system prompt."""
    profile = cf.read_profile()
    last = cf.latest_notes(st.id)
    homework = cf.read_homework()
    return {
        'firstSession': not last,
        'text': P.context_block(
            profile,
            {'label': cf.fmt_date(cf.date_from_id(last['id'])), 'notes': last['notes']} if last else None,
            homework,
            cf.fmt_date(datetime.now()),
            st.mood_start,
        ),
    }


def estimate_tokens(s: str) -> int:
    return -(-js_len(s) * 2 // 7)  # ceil(length / 3.5)


def fit_messages(system: str, convo: list[dict[str, str]]) -> list[dict[str, str]]:
    """System prompt plus as much recent conversation as fits in the context window."""
    budget = config['contextTokens'] - 1200 - estimate_tokens(system)
    kept: list[dict[str, str]] = []
    used = 0
    for m in reversed(convo):
        cost = estimate_tokens(m['content']) + 8
        if used + cost > budget and len(kept) >= 2:
            break
        kept.insert(0, m)
        used += cost
    # Chat templates expect a user turn before the first assistant turn.
    if kept and kept[0].get('role') == 'assistant':
        kept.insert(0, {'role': 'user', 'content': '[The session has started.]'})
    return [{'role': 'system', 'content': system}, *kept]


def _letter_words(t: str) -> set[str]:
    """The set of words in t, a word being a run of letters and apostrophes (/[\\p{L}']+/gu)."""
    words: set[str] = set()
    cur: list[str] = []
    for ch in t.lower():
        if ch == "'" or unicodedata.category(ch).startswith('L'):
            cur.append(ch)
        elif cur:
            words.add(''.join(cur))
            cur = []
    if cur:
        words.add(''.join(cur))
    return words


def is_repeat(reply: str, messages: list[dict[str, str]]) -> bool:
    """True if the reply mostly repeats one of the companion's earlier replies."""
    a = _letter_words(reply)
    for m in messages:
        if m['role'] != 'assistant':
            continue
        b = _letter_words(m['content'])
        shared = sum(1 for w in a if w in b)
        if shared / max(1, min(len(a), len(b))) > 0.85 and abs(len(a) - len(b)) < 8:
            return True
    return False


def _save_reply(st: LiveSession, reply: str) -> None:
    if reply:
        cf.append_entry(st.id, 'assistant', reply)
        st.messages.append({'role': 'assistant', 'content': reply})


async def _close_quietly(gen: Any) -> None:
    try:
        await gen.aclose()
    except BaseException:
        pass


async def stream_reply(st: LiveSession, model_convo: list[dict[str, str]]) -> AsyncIterator[dict[str, Any]]:
    """Streams one companion reply: token events, maybe a replace event, then done.

    If the person goes away mid-reply (the generator is closed or cancelled), reading from
    Ollama stops and whatever had arrived is still saved, as the JS did on an aborted fetch.
    """
    full = ''
    pieces = stream_chat(model_convo)
    try:
        try:
            async for piece in pieces:
                full += piece
                yield {'type': 'token', 'text': piece}
        except Exception as err:
            yield {'type': 'error', 'message': str(err)}
    except BaseException:  # GeneratorExit or CancelledError: the client disconnected
        _save_reply(st, clean_reply(full))
        raise
    finally:
        await _close_quietly(pieces)

    reply = clean_reply(full)
    try:
        # Small models occasionally repeat an earlier reply word for word. If so, ask again.
        if reply and is_repeat(reply, st.messages):
            try:
                last = model_convo[-1]
                retry = clean_reply(
                    await chat(
                        [
                            *model_convo[:-1],
                            {
                                **last,
                                'content': f"{last['content']}\n\n[Your draft reply repeated something you already said. Respond freshly to this latest message, without repeating earlier replies.]",
                            },
                        ],
                        {'temperature': 0.9},
                    )
                )
                if retry and not is_repeat(retry, st.messages):
                    reply = retry
                    yield {'type': 'replace', 'text': reply}
            except Exception as err:
                print('Retry after a repeated reply failed:', err, file=sys.stderr)
    finally:
        _save_reply(st, reply)
    yield {'type': 'done', 'text': reply}


def _acquire(st: LiveSession) -> None:
    if st.busy:
        raise HttpError(409, 'Still working on the last reply.')
    st.busy = True


def _mid_stream_error(err: Exception) -> dict[str, str]:
    """An error after the stream has started is reported as a stream event, like the JS error handler."""
    status = getattr(err, 'status', None) or 500
    if status >= 500:
        traceback.print_exception(err)
    message = f'Something went wrong: {err}' if status >= 500 else str(err)
    return {'type': 'error', 'message': message}


async def _locked_stream(st: LiveSession, body: AsyncIterator[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """Runs body's events, then releases the busy flag (also when closed early)."""
    try:
        yield {}  # primer: see _start(); never reaches the client
        try:
            async for ev in body:
                yield ev
        except Exception as err:
            yield _mid_stream_error(err)
        finally:
            await _close_quietly(body)
    finally:
        st.busy = False


async def _start(st: LiveSession, body: AsyncIterator[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    # Run the wrapper up to its first yield, so that its finally (which releases the busy flag)
    # runs even if the response is never streamed, e.g. when the client has already gone.
    gen = _locked_stream(st, body)
    await gen.__anext__()
    return gen


async def opening(id: str) -> AsyncIterator[dict[str, Any]]:
    """The companion's greeting for a new session."""
    st = await get_live(id)
    if st.messages:
        raise HttpError(409, 'This session has already started.')
    _acquire(st)
    try:
        ctx = build_context(st)
        convo = [{'role': 'user', 'content': P.opening_instruction(ctx['firstSession'], st.mood_start)}]
        body = stream_reply(st, [{'role': 'system', 'content': P.system_prompt(ctx['text'])}, *convo])
        return await _start(st, body)
    except BaseException:
        st.busy = False
        raise


async def reply(id: str, text: str) -> AsyncIterator[dict[str, Any]]:
    """Saves the person's message and streams the companion's answer."""
    st = await get_live(id)
    _acquire(st)
    try:
        history = list(st.messages)
        earlier = [m['content'] for m in history if m['role'] == 'user']
        cf.append_entry(id, 'user', text)
        st.messages.append({'role': 'user', 'content': text})
        return await _start(st, _reply_events(st, id, text, history, earlier))
    except BaseException:
        st.busy = False
        raise


async def _reply_events(
    st: LiveSession, id: str, text: str, history: list[dict[str, str]], earlier: list[str]
) -> AsyncIterator[dict[str, Any]]:
    a = await assess(text, earlier)
    risk, abuse, eating = a['risk'], a['abuse'], a['eating']
    if risk == 'high':
        yield {'type': 'safety', 'level': 'high', 'resources': config.get('crisisResources')}
        cf.append_entry(id, 'safety', 'Possible risk of self-harm. Helpline numbers were shown.')
    if abuse:
        yield {'type': 'safety', 'level': 'abuse', 'resources': config.get('abuseResources')}
        cf.append_entry(id, 'safety', 'Possible violence or abuse by someone else. Helpline numbers were shown.')
    notes = [
        P.CRISIS_NOTE if risk == 'high' else P.CONCERN_NOTE if risk == 'concern' else None,
        P.ABUSE_NOTE if abuse else None,
        P.EATING_NOTE if eating else None,
    ]

    # In a crisis the model should focus on safety, not techniques.
    reference = None
    if not (risk == 'high' or abuse):
        reference, sources = await find_reference(text, history)
        if sources:
            yield {'type': 'sources', 'items': sources}

    ctx = build_context(st)
    convo = list(st.messages)
    extras = [x for x in [*notes, reference] if x]
    if extras:
        convo[-1] = {'role': 'user', 'content': f'{text}\n\n' + '\n\n'.join(extras)}
    async for ev in stream_reply(st, fit_messages(P.system_prompt(ctx['text']), convo)):
        yield ev


_SPLIT_WS = re.compile(WS + '+')


async def find_reference(text: str, history: list[dict[str, str]]) -> tuple[str | None, list[dict[str, Any]]]:
    """Looks up techniques and manual passages for this turn: (note for the model, sources to show).

    Never blocks the reply on failure.
    """
    words = len(_SPLIT_WS.split(text))
    if words < 4:
        return None, []  # "ok", "thanks", "yes"
    # A short reply ("yes, let's try that") answers whatever the companion just offered,
    # so search with that. A medium one continues the person's previous message.
    last_reply = next((m['content'] for m in reversed(history) if m['role'] == 'assistant'), None)
    prev_user = next((m['content'] for m in reversed(history) if m['role'] == 'user'), None)
    query = text
    if words < 12 and last_reply:
        query = f'{last_reply}\n{text}'
    elif words < 25 and prev_user:
        query = f'{prev_user}\n{text}'
    # Same order as the JS: the sources are worked out (and shown) before the note is built,
    # so they are still shown if building the note fails.
    try:
        hits = await K.retrieve(query)
        sources = K.sources_for(hits)
    except Exception as err:
        print('Knowledge search failed:', err, file=sys.stderr)
        return None, []
    try:
        return K.reference_note(hits), sources
    except Exception as err:
        print('Knowledge search failed:', err, file=sys.stderr)
        return None, sources


def _tail_utf16(t: str, max_chars: int) -> str:
    """t.slice(-maxChars): the last max_chars UTF-16 code units (a split emoji is dropped)."""
    out: list[str] = []
    n = 0
    for ch in reversed(t):
        w = 2 if ord(ch) > 0xFFFF else 1
        if n + w > max_chars:
            break
        out.append(ch)
        n += w
    return ''.join(reversed(out))


def transcript_text(session: dict[str, Any], max_chars: int) -> str:
    name = {
        'user': 'PERSON',
        'assistant': f"{config['companionName'].upper()} (you)",
        'safety': 'SAFETY SYSTEM',
    }
    t = '\n\n'.join(f"{name[e['role']]}: {e['text']}" for e in session['entries'])
    if js_len(t) > max_chars:
        t = '[Earlier part of the session omitted]\n\n' + _tail_utf16(t, max_chars)
    return t


_PLAN_LINE = re.compile(WS + r'*[-*]' + WS + r'+(?:\[[ xX]\]' + WS + r'+)?(' + DOT + r'+)')
_TRAILING_PUNCT = re.compile(r'[.;]+\Z')
_NOTHING = re.compile(r'(nothing|none|no(?![A-Za-z0-9_]))', re.IGNORECASE | re.ASCII)
_AGREED = re.compile(r'(?:agreed|decided|wants|plans) to' + WS + '+', re.IGNORECASE)
_JS_IU_WORD = re.compile(r'[A-Za-z0-9_\u017f\u212a]')


def _strip_agreed(t: str) -> str:
    """t.replace(/^[\\p{L} ]{1,30}?\\b(?:agreed|decided|wants|plans) to\\s+/iu, '')."""
    for n in range(1, min(30, len(t)) + 1):
        ch = t[n - 1]
        if ch != ' ' and not unicodedata.category(ch).startswith('L'):
            return t  # the prefix may only hold letters and spaces
        # \b before the verb: the previous character is not a word character.
        if _JS_IU_WORD.match(ch):
            continue
        m = _AGREED.match(t, n)
        if m:
            return t[m.end() :]
    return t


def _capitalise(t: str) -> str:
    """t.charAt(0).toUpperCase() + t.slice(1)."""
    if not t or ord(t[0]) > 0xFFFF:
        return t
    return t[0].upper() + t[1:]


def plan_items(notes: str) -> list[str]:
    """Bullet lines under "Plan until next time", skipping "Nothing agreed."."""
    section = cf.extract_section(notes, 'Plan until next time') or ''
    items: list[str] = []
    for line in re.split(r'\r?\n', section):
        m = _PLAN_LINE.fullmatch(line)
        if not m:
            continue
        t = _TRAILING_PUNCT.sub('', js_trim(m.group(1)), count=1)
        if not t or _NOTHING.match(t):
            continue
        # "Arjun agreed to try writing..." -> "Try writing..."
        items.append(_capitalise(_strip_agreed(t)))
    return items[:5]


_FENCE_OPEN = re.compile(r'\A```(?:markdown|md)?' + WS + r'*\n?', re.IGNORECASE | re.ASCII)
_FENCE_CLOSE = re.compile(r'\n?```' + WS + r'*\Z')


def strip_fences(t: str) -> str:
    return js_trim(_FENCE_CLOSE.sub('', _FENCE_OPEN.sub('', t, count=1), count=1))


def looks_like_profile(md: str, old_md: str) -> bool:
    found = [
        h
        for h in cf.PROFILE_HEADINGS
        if re.search(BOL + '##' + WS + '+' + h.replace("'", "['’]"), md, re.IGNORECASE | re.ASCII)
    ]
    return (
        md.startswith('# Profile')
        and len(found) >= len(cf.PROFILE_HEADINGS) - 1
        and js_len(md) >= min(200, js_len(old_md) * 0.5)
    )


_TITLE_LINE = re.compile(r'\A#' + WS + DOT + r'*\n+')


async def end_session(id: str, mood_end: int | None) -> dict[str, Any]:
    """Writes the session notes, homework, mood row and updated profile: {notes, profileUpdated}."""
    st = await get_live(id)
    _acquire(st)
    try:
        # A retry after a failed attempt must not record the end mood twice.
        if mood_end and cf.read_session(id)['moodEnd'] is None:
            cf.append_mood_end(id, mood_end)
        session = cf.read_session(id)
        if not any(e['role'] == 'user' for e in session['entries']):
            cf.delete_session(id)
            live.pop(id, None)
            return {'notes': None, 'discarded': True}

        when = cf.date_from_id(id)
        transcript = transcript_text(session, math.floor((config['contextTokens'] - 1500) * 3))
        body = strip_fences(
            await chat(
                [
                    {'role': 'system', 'content': P.notes_prompt()},
                    {'role': 'user', 'content': f'Transcript of the session on {cf.fmt_date(when)}:\n\n{transcript}'},
                ],
                {'temperature': 0.3, 'num_predict': 1200},
            )
        )
        # The small model sometimes stops before the last section; keep the structure complete.
        for h in P.NOTE_SECTIONS:
            if not re.search(BOL + '##' + WS + '+' + h, body, re.IGNORECASE | re.ASCII):
                body += f'\n\n## {h}\nNot recorded.'
        mood_start, mood_end_rec = session['moodStart'], session['moodEnd']
        mood = (
            f"Mood: {'?' if mood_start is None else mood_start}/10 at the start, {'?' if mood_end_rec is None else mood_end_rec}/10 at the end.\n\n"
            if mood_start or mood_end_rec
            else ''
        )
        notes = f'# Session notes: {cf.fmt_date(when)}, {cf.fmt_time(when)}\n\n{mood}{_TITLE_LINE.sub("", body, count=1)}'
        cf.write_notes(id, notes)

        cf.add_homework(plan_items(notes), cf.fmt_date(when))
        cf.append_mood(id, mood_start, mood_end_rec)

        profile_updated = False
        try:
            old_profile = cf.read_profile()
            updated = strip_fences(
                await chat(
                    [
                        {'role': 'system', 'content': P.profile_prompt()},
                        {
                            'role': 'user',
                            'content': f'Current profile:\n\n{old_profile}\n\nNotes from the latest session:\n\n{notes}',
                        },
                    ],
                    {'temperature': 0.2, 'num_predict': 900},
                )
            )
            if looks_like_profile(updated, old_profile):
                cf.write_profile(updated)
                profile_updated = True
        except Exception as err:
            print('Profile update failed:', err, file=sys.stderr)

        live.pop(id, None)
        return {'notes': notes, 'profileUpdated': profile_updated}
    finally:
        st.busy = False

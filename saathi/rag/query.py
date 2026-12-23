"""Contextual query building for conversational retrieval.

A chat message often only makes sense with what came before it: "yes, let's try that" answers
the companion's last offer, and a medium-length message usually continues the person's previous
one. The search query is therefore the message joined with the right piece of context, and very
short messages ("ok", "thanks") are not searched at all.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from ._js import WS

MIN_WORDS = 4  # below this, don't search ("ok", "thanks", "yes")
SHORT_WORDS = 12  # below this, a reply to the companion's last message: search with it
MEDIUM_WORDS = 25  # below this, a continuation of the person's previous message: search with it

_SPLIT_WS = re.compile(WS + '+')


def word_count(text: str) -> int:
    """Words as JavaScript's ``text.split(/\\s+/).length`` counts them (leading space counts as one)."""
    return len(_SPLIT_WS.split(text))


def build_query(text: str, history: Sequence[Mapping[str, str]]) -> str | None:
    """The search query for a message, or None if the message is too short to search.

    ``history`` is the conversation before the message, as ``{'role', 'content'}`` dicts.
    """
    words = word_count(text)
    if words < MIN_WORDS:
        return None
    last_reply = next((m['content'] for m in reversed(history) if m['role'] == 'assistant'), None)
    prev_user = next((m['content'] for m in reversed(history) if m['role'] == 'user'), None)
    if words < SHORT_WORDS and last_reply:
        return f'{last_reply}\n{text}'
    if words < MEDIUM_WORDS and prev_user:
        return f'{prev_user}\n{text}'
    return text

"""Prompt augmentation: turning retrieval hits into a hidden reference note.

The note is appended, invisibly, to the person's latest message, so the model can draw on a
technique card or a manual passage without the person seeing it. Cards are trimmed to their
practical sections to keep the context short, and the note opens with instructions that keep
the model listening first and stop it from quoting the material or importing its examples.
"""

from __future__ import annotations

import re
from typing import Any

from ..config import config
from ._js import MISSING, WS_CHARS, js_str, present

# Card sections worth passing to the model; the rest (background, references) stays out.
KEEP_SECTIONS: tuple[str, ...] = (
    'How to guide it', 'Things to say', 'Watch out for', 'The six steps', 'TIPP', 'DEAR MAN',
    'Common traps', 'Key ideas', 'The worry tree', 'Worry time', 'The panic cycle',
)

_SECTION_SPLIT = re.compile(r'\n(?=## )')


def card_essentials(text: str) -> str:
    """Just "How to guide it", "Things to say" and "Watch out for", to keep the note short."""
    sections = _SECTION_SPLIT.split(text)
    picked = [s for s in sections if any(s.startswith(f'## {k}') for k in KEEP_SECTIONS)]
    return '\n'.join(picked or sections).strip(WS_CHARS)


def _preamble(companion_name: str) -> str:
    return (
        f"[Reference material for {companion_name}, found automatically, so it may not fit. Use it only if it matches what the person has actually said. The example lines are generic: never bring up topics, people or details from them (such as parents, exams or work) unless the person mentioned them. Don't quote it or mention that you have it, and ask before starting any exercise. Listening and reflecting still come first.]"
    )


def reference_note(hits: dict[str, list[dict[str, Any]]], companion_name: str | None = None) -> str | None:
    """The reference note added (invisibly) to the person's latest message, or None without hits."""
    cards, passages = hits['cards'], hits['passages']
    if not cards and not passages:
        return None
    parts = [_preamble(config['companionName'] if companion_name is None else companion_name)]
    for c in cards:
        parts.append(f"Technique that may fit: {js_str(c['it'].get('title', MISSING))}\n{card_essentials(c['it']['text'])}")
    for p in passages:
        parts.append(f"From the {js_str(p['it'].get('title', MISSING))} (a clinician's manual; adapt, don't copy):\n{js_str(p['it'].get('text', MISSING))}")
    return '\n\n'.join(parts)


def sources_for(hits: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """What the interface shows under a reply as "drawn from"."""
    return [
        *(present({'kind': 'card', 'id': c['it'].get('id', MISSING), 'title': c['it'].get('title', MISSING)}) for c in hits['cards']),
        *(present({'kind': 'passage', 'title': p['it'].get('title', MISSING), 'page': p['it'].get('page', MISSING)}) for p in hits['passages']),
    ]

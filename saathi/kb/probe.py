"""Shows what the knowledge search returns for sample messages, with scores.

    python -m saathi.kb.probe                  run the built-in samples
    python -m saathi.kb.probe "your message"   try your own
"""

from __future__ import annotations

import asyncio
import sys
from decimal import ROUND_HALF_UP, Decimal

from saathi.knowledge import THRESHOLDS, load_index, search

SAMPLES = [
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
]


def _js_number(v: object) -> str:
    """A number as JavaScript prints it (1.0 -> '1')."""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _js_object(d: dict) -> str:
    """Prints a flat dict the way Node's console.log prints an object: { card: 0.36, ... }."""
    return '{ ' + ', '.join(f'{k}: {_js_number(v)}' for k, v in d.items()) + ' }'


def _to_fixed(x: float, digits: int = 3) -> str:
    """Number.prototype.toFixed: rounds the exact binary value, ties away from zero."""
    return str(Decimal(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))


def _js_slice(text: str, end: int) -> str:
    """String.prototype.slice(0, end), counting UTF-16 code units like JavaScript."""
    return text.encode('utf-16-le', 'surrogatepass')[: 2 * end].decode('utf-16-le', 'replace')


def _js(value: object) -> str:
    return 'undefined' if value is None else str(value)


async def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    samples = args if args else SAMPLES

    load_index()
    print('thresholds', _js_object(THRESHOLDS))
    for q in samples:
        ranked = await search(q)
        cards = [s for s in ranked if s['it']['kind'] == 'card'][:3]
        passages = [s for s in ranked if s['it']['kind'] == 'passage'][:2]
        print(f'\n> {q}')
        for s in cards:
            print(f"  card    {_to_fixed(s['score'])} (cos {_to_fixed(s['cos'])})  {_js(s['it'].get('title'))}")
        for s in passages:
            it = s['it']
            print(
                f"  passage {_to_fixed(s['score'])} (cos {_to_fixed(s['cos'])})  "
                f"{_js(it.get('title'))} p.{_js(it.get('page'))}: {_js_slice(it['text'], 90)}..."
            )


if __name__ == '__main__':
    # Node always writes UTF-8; do the same so passages print even when output is redirected.
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    asyncio.run(main())

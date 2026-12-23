"""JavaScript-compatible string helpers shared by the RAG modules.

Saathi began as a Node.js app and its knowledge index, reference notes and chunk
boundaries were defined by JavaScript semantics. These helpers reproduce the few
details that matter (JavaScript's whitespace set, ``trim()``, and how template
literals print missing values) so the Python pipeline produces byte-identical text.
"""

from __future__ import annotations

from typing import Any

# The characters JavaScript's \s matches and String.prototype.trim() removes.
WS_CHARS = '\t\n\v\f\r \u00a0\u1680' + ''.join(chr(c) for c in range(0x2000, 0x200B)) + '\u2028\u2029\u202f\u205f\u3000\ufeff'
# The same set as a regular-expression character class.
WS = '[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]'


class _Missing:
    """Stands in for JavaScript's ``undefined`` (a key that is absent, as opposed to ``None``/null)."""

    _instance: _Missing | None = None

    def __new__(cls) -> _Missing:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return 'MISSING'


MISSING: Any = _Missing()


def js_trim(s: str) -> str:
    """String.prototype.trim(): strips exactly JavaScript's whitespace set."""
    return s.strip(WS_CHARS)


def js_str(value: Any) -> str:
    """A value as a JavaScript template literal shows it (missing -> 'undefined', None -> 'null')."""
    if value is MISSING:
        return 'undefined'
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
        return str(int(value))
    if isinstance(value, list):
        return ','.join('' if v is None or v is MISSING else js_str(v) for v in value)
    if isinstance(value, dict):
        return '[object Object]'
    return str(value)


def present(d: dict[str, Any]) -> dict[str, Any]:
    """Drops keys whose value is missing, as JSON.stringify drops undefined ones."""
    return {k: v for k, v in d.items() if v is not MISSING}

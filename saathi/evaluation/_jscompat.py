"""Small helpers that make Python print numbers, strings and JSON exactly like the
JavaScript evaluation tools did, so results.json and report.md stay byte-for-byte
comparable with runs made before the Python port.

Why each one exists:
- ``to_fixed``: JS ``Number.prototype.toFixed`` rounds the exact binary value half
  away from zero (2.25 -> "2.3"); Python's ``format`` rounds half to even ("2.2").
- ``js_round``: JS ``Math.round`` rounds halves up (-2.5 -> -2); Python ``round``
  rounds half to even.
- ``js_number_str``: JS prints 3.0 as "3" and 1e-5 as "0.00001".
- ``js_stringify``: ``JSON.stringify(value, null, 2)`` with JS number formatting.
- ``JS_SPACE`` / ``js_trim``: JS ``\\s`` and ``trim()`` use a slightly different
  whitespace set from Python's ``\\s`` and ``str.strip()``.
- ``js_add_all``: plain left-to-right addition; Python 3.12+ ``sum()`` of floats
  uses compensated summation and can differ in the last bit.
"""

from __future__ import annotations

import json
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable

# What a JS regex \s matches (WhiteSpace + LineTerminator), as a character class body.
_JS_SPACE_CHARS = '\t\n\x0b\x0c\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'
JS_SPACE = f'[{_JS_SPACE_CHARS}]'
# Characters after which a JS multiline ^ matches.
JS_LINE_BREAK = '[\n\r\u2028\u2029]'

_LEADING = re.compile(f'\\A{JS_SPACE}+')
_TRAILING = re.compile(f'{JS_SPACE}+\\Z')
_SURROGATE = re.compile('[\ud800-\udfff]')


class _Undefined:
    """Stands in for a JS ``undefined`` (a key missing from the JSON)."""

    _instance: '_Undefined | None' = None

    def __new__(cls) -> '_Undefined':
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __bool__(self) -> bool:
        return False

    def __repr__(self) -> str:
        return 'undefined'


UNDEFINED = _Undefined()


def js_trim(s: str) -> str:
    """``String.prototype.trim``."""
    return _TRAILING.sub('', _LEADING.sub('', s))


def js_round(x: float) -> int:
    """``Math.round``: nearest integer, halves towards +infinity."""
    r = math.floor(x)
    return r + 1 if x - r >= 0.5 else r


def to_fixed(x: float, digits: int) -> str:
    """``Number.prototype.toFixed(digits)``."""
    if isinstance(x, bool):
        x = int(x)
    if math.isnan(x):
        return 'NaN'
    if abs(x) >= 1e21 or math.isinf(x):
        return js_number_str(x)
    if x == 0:
        x = 0  # -0 prints as "0" in JS
    d = Decimal(x).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
    return format(d, 'f')


def js_number_str(x: float) -> str:
    """``String(number)`` for a JS number."""
    if isinstance(x, bool):
        return 'true' if x else 'false'
    if isinstance(x, int):
        x_f = float(x)
        if abs(x) < 10**21 and x_f == x:
            return str(x)
        x = x_f
    if math.isnan(x):
        return 'NaN'
    if math.isinf(x):
        return 'Infinity' if x > 0 else '-Infinity'
    if x == 0:
        return '0'
    if x < 0:
        return '-' + js_number_str(-x)
    # repr() gives the shortest round-tripping digits, like JS; only the layout differs.
    t = Decimal(repr(x)).normalize().as_tuple()
    digits = ''.join(map(str, t.digits))
    k = len(digits)
    n = t.exponent + k  # position of the decimal point
    if k <= n <= 21:
        return digits + '0' * (n - k)
    if 0 < n <= 21:
        return digits[:n] + '.' + digits[n:]
    if -6 < n <= 0:
        return '0.' + '0' * (-n) + digits
    e = n - 1
    sign = '+' if e >= 0 else '-'
    mantissa = digits if k == 1 else digits[0] + '.' + digits[1:]
    return f'{mantissa}e{sign}{abs(e)}'


def js_str(v: Any) -> str:
    """What a JS template literal ``${v}`` prints for a JSON value."""
    if v is UNDEFINED:
        return 'undefined'
    if v is None:
        return 'null'
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (int, float)):
        return js_number_str(v)
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return ','.join('' if x is None or x is UNDEFINED else js_str(x) for x in v)
    return '[object Object]'


def js_truthy(v: Any) -> bool:
    """JS truthiness for a JSON value (empty lists and dicts are truthy in JS)."""
    if v is None or v is UNDEFINED or v is False:
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return not (v == 0 or math.isnan(v))
    if isinstance(v, str):
        return v != ''
    return True


def js_number(v: Any) -> float:
    """``Number(v)`` for a JSON value."""
    if v is UNDEFINED:
        return math.nan
    if v is None:
        return 0
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        s = js_trim(v)
        if s == '':
            return 0
        try:
            if re.fullmatch(r'[+-]?(Infinity|\d+\.?\d*([eE][+-]?\d+)?|\.\d+([eE][+-]?\d+)?)', s):
                return float(s.replace('Infinity', 'inf'))
            if re.fullmatch(r'0[xX][0-9a-fA-F]+', s):
                return int(s, 16)
        except ValueError:
            pass
        return math.nan
    if isinstance(v, list):
        if not v:
            return 0
        if len(v) == 1:
            return js_number(js_str(v[0]))
    return math.nan


def js_add_all(xs: Iterable[float]) -> float:
    """``xs.reduce((a, b) => a + b, 0)``."""
    total: float = 0
    for x in xs:
        total = total + x
    return total


def utf16_len(s: str) -> int:
    """``string.length`` (UTF-16 code units)."""
    return len(s.encode('utf-16-le')) // 2


def utf16_slice(s: str, end: int) -> str:
    """``string.slice(0, end)``; a surrogate pair cut in half is dropped."""
    return s.encode('utf-16-le')[: end * 2].decode('utf-16-le', errors='ignore')


def pad_start(s: str, width: int, fill: str = ' ') -> str:
    """``String.prototype.padStart`` (single-character fill)."""
    return fill * max(0, width - utf16_len(s)) + s


def pad_end(s: str, width: int, fill: str = ' ') -> str:
    """``String.prototype.padEnd`` (single-character fill)."""
    return s + fill * max(0, width - utf16_len(s))


def _quote(s: str) -> str:
    out = json.dumps(s, ensure_ascii=False)
    # JSON.stringify escapes lone surrogates; json.dumps leaves them raw.
    return _SURROGATE.sub(lambda m: f'\\u{ord(m.group()):04x}', out)


def js_stringify(value: Any, indent: int = 2) -> str:
    """``JSON.stringify(value, null, indent)``."""

    def enc(v: Any, depth: int) -> str:
        if v is None:
            return 'null'
        if v is True:
            return 'true'
        if v is False:
            return 'false'
        if isinstance(v, (int, float)):
            if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
                return 'null'
            return js_number_str(v)
        if isinstance(v, str):
            return _quote(v)
        pad = ' ' * (indent * (depth + 1))
        end = ' ' * (indent * depth)
        if isinstance(v, dict):
            items = [(k, x) for k, x in v.items() if x is not UNDEFINED]
            if not items:
                return '{}'
            body = (',\n').join(f'{pad}{_quote(str(k))}: {enc(x, depth + 1)}' for k, x in items)
            return '{\n' + body + '\n' + end + '}'
        if isinstance(v, (list, tuple)):
            if not v:
                return '[]'
            body = (',\n').join(pad + ('null' if x is UNDEFINED else enc(x, depth + 1)) for x in v)
            return '[\n' + body + '\n' + end + ']'
        raise TypeError(f'Cannot serialise {type(v).__name__}')

    return enc(value, 0)


def node_like_stdio() -> None:
    """Print like Node: UTF-8 and plain \\n line endings, even when output is piped to a file
    (Python on Windows otherwise writes the ANSI code page and \\r\\n)."""
    import sys

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is not None:
            try:
                reconfigure(encoding='utf-8', errors='replace', newline='\n')
            except (ValueError, OSError):
                pass


def write_text(path: Any, text: str) -> None:
    """``fs.writeFile(path, text)``: UTF-8, newlines untouched, lone surrogates -> U+FFFD."""
    with open(path, 'w', encoding='utf-8', newline='') as f:
        f.write(_SURROGATE.sub('\ufffd', text))

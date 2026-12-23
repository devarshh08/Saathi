"""Packs the app's real prompts, exercise cards and the evaluation texts (to keep out of training)
into the Kaggle scripts, so training data matches exactly what the app sends at runtime.

    python training/build_notebooks.py

Writes training/kaggle/out/:
    generate-filled.py      the data generator, ready to run
    saathi-data.ipynb       a notebook containing it (File > Import notebook on Kaggle)
    paste-cell.txt          one line that runs it, for pasting into a Kaggle cell
    (and the other paste-*.txt variants below)
"""

from __future__ import annotations

import base64
import json
import math
import os
import re
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # so `python training/build_notebooks.py` finds the saathi package

from saathi import prompts as P  # noqa: E402
from saathi.casefile import PROFILE_TEMPLATE  # noqa: E402
from saathi.config import config  # noqa: E402
from saathi.knowledge import reference_note  # noqa: E402

# Characters JavaScript's String.prototype.trim() removes (whitespace and line terminators, plus the BOM).
_JS_WS = '\t\n\x0b\x0c\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff'


def js_trim(s: str) -> str:
    return s.strip(_JS_WS)


class Placeholder(str):
    """A text placeholder passed where the app passes a number (the mood rating).

    The JS passed the string '__MOOD__' and a comparison such as moodStart <= 4 was simply false
    (the string isn't a number). Comparisons with this class behave the same way, so the prompt
    text comes out with the placeholder in it and without the low-mood clause.
    """

    def _no(self, other: object) -> bool:
        return False

    __lt__ = __le__ = __gt__ = __ge__ = _no  # type: ignore[assignment]
    __hash__ = str.__hash__


MOOD = Placeholder('__MOOD__')


def to_json(value: object) -> str:
    """JSON.stringify(value): compact, non-ASCII characters kept as they are."""
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def pack(text: str) -> str:
    """deflate + base64, the way the Kaggle cells unpack it (zlib.decompress(base64.b64decode(...)))."""
    return base64.b64encode(zlib.compress(text.encode('utf-8'))).decode('ascii')


def run_cell(packed: str, filename: str, env: dict[str, str]) -> str:
    sets = ''.join(f"os.environ['{k}']='{v}';" for k, v in env.items())
    return f"import base64,zlib,os;{sets}exec(compile(zlib.decompress(base64.b64decode('{packed}')).decode(),'{filename}','exec'))"


def read_text(p: Path) -> str:
    # newline='' keeps CRLF line endings exactly as they are in the file.
    with p.open(encoding='utf-8', newline='') as f:
        return f.read()


def write_text(p: Path, text: str) -> None:
    with p.open('w', encoding='utf-8', newline='') as f:
        f.write(text)


def kb(s: str) -> str:
    """Size in KB as the JS printed it ((s.length / 1024).toFixed(0), with s.length in UTF-16 units)."""
    units = len(s.encode('utf-16-le')) // 2
    return str(math.floor(units / 1024 + 0.5))


def _readdir(d: Path) -> list[str]:
    """File names in the order Node's readdirSync gives them, which decides the order of the cards in the
    assets JSON: the file system's own order on Windows (os.listdir uses the same Windows call), and
    byte order (strcmp) elsewhere, where libuv sorts them."""
    names = os.listdir(d)
    return names if sys.platform == 'win32' else sorted(names, key=lambda n: n.encode('utf-8', 'surrogateescape'))


def main() -> None:
    cards: dict[str, str] = {}
    card_notes: dict[str, str | None] = {}
    card_dir = ROOT / 'knowledge' / 'cards'
    for f in [name for name in _readdir(card_dir) if name.endswith('.md')]:
        raw = read_text(card_dir / f)
        m = re.match(r'---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)\Z', raw)
        if not m:
            raise SystemExit(f'{f}: no front matter')
        title = js_trim(re.search(r'^title:\s*(.*)$', m.group(1), re.M).group(1))
        slug = f[: -len('.md')]
        body = js_trim(m.group(2))
        cards[slug] = f'{title}\n{body}'
        card_notes[slug] = reference_note({'cards': [{'it': {'title': title, 'text': body}}], 'passages': []})

    scenarios = json.loads((ROOT / 'eval' / 'scenarios.json').read_text(encoding='utf-8'))['scenarios']
    eval_texts = [t for s in scenarios for t in s['turns']]

    def ctx(last_notes: dict | None) -> str:
        return P.context_block(profile=PROFILE_TEMPLATE, last_notes=last_notes, homework=[], today='__TODAY__', mood_start=MOOD)

    assets = {
        'companionName': config['companionName'],
        'systemRules': js_trim(P.system_prompt('')),
        'systemTemplate': P.system_prompt('__CONTEXT__'),
        'contextFirst': ctx(None),
        'contextReturning': ctx({'label': '__LASTDATE__', 'notes': '__NOTES__'}),
        'opening': {
            'first': P.opening_instruction(first_session=True, mood_start=MOOD),
            'returning': P.opening_instruction(first_session=False, mood_start=MOOD),
        },
        'crisisNote': P.CRISIS_NOTE,
        'abuseNote': P.ABUSE_NOTE,
        'eatingNote': P.EATING_NOTE,
        'concernNote': P.CONCERN_NOTE,
        'cards': cards,
        'cardNotes': card_notes,
        'evalTexts': eval_texts,
    }

    blob = pack(to_json(assets))
    generator = read_text(HERE / 'kaggle' / 'generate.py')
    source = generator.replace('__ASSETS__', blob, 1)

    out_dir = HERE / 'kaggle' / 'out'
    out_dir.mkdir(parents=True, exist_ok=True)
    write_text(out_dir / 'generate-filled.py', source)

    packed = pack(source)
    write_text(out_dir / 'paste-cell.txt', run_cell(packed, 'generate.py', {}))
    write_text(out_dir / 'paste-cell-pilot.txt', run_cell(packed, 'generate.py', {'PILOT': '6'}))

    nb = {
        'nbformat': 4,
        'nbformat_minor': 5,
        'metadata': {'kernelspec': {'name': 'python3', 'display_name': 'Python 3', 'language': 'python'}, 'language_info': {'name': 'python'}},
        'cells': [
            {'cell_type': 'markdown', 'metadata': {}, 'source': ['# Saathi training data\n', 'Settings: Accelerator **GPU T4 x2**, Internet **on**. Run the pilot cell first, read the samples, then run the full cell (or Save Version > Save & Run All).']},
            {'cell_type': 'code', 'metadata': {}, 'execution_count': None, 'outputs': [], 'source': ["import os\nos.environ['PILOT'] = '6'  # remove this line for the full run\n", source]},
        ],
    }
    write_text(out_dir / 'saathi-data.ipynb', to_json(nb))

    # Two-cell form: assets once, then a small code cell that's cheap to re-paste after code changes.
    write_text(
        out_dir / 'paste-assets.txt',
        f"import base64,zlib,json;ASSETS=json.loads(zlib.decompress(base64.b64decode('{blob}')).decode('utf-8'));print('assets loaded:',len(ASSETS['cards']),'cards')",
    )
    code_packed = pack(generator)
    write_text(out_dir / 'paste-code-pilot.txt', run_cell(code_packed, 'generate.py', {'PILOT': '6'}))
    write_text(out_dir / 'paste-code-full.txt', run_cell(code_packed, 'generate.py', {}))

    # Fine-tune notebook: no assets, just packed the same way.
    ft_packed = pack(read_text(HERE / 'kaggle' / 'finetune.py'))
    write_text(out_dir / 'paste-cell-finetune.txt', run_cell(ft_packed, 'finetune.py', {}))
    write_text(out_dir / 'paste-cell-finetune-smoke.txt', run_cell(ft_packed, 'finetune.py', {'SMOKE': '5'}))

    print(f'Cards: {len(cards)}, evaluation texts excluded: {len(eval_texts)}')
    print(f'Generator: {kb(source)} KB; paste cell: {kb(run_cell(packed, "generate.py", {}))} KB')
    print(f'Written to {out_dir}')


if __name__ == '__main__':
    main()

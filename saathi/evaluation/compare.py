"""Compares two evaluation runs, e.g. the baseline and a fine-tuned model.

    python -m saathi.evaluation.compare eval/results/<before> eval/results/<after>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from ._jscompat import UNDEFINED, js_round, js_str, node_like_stdio, pad_end, pad_start, to_fixed
from .report import metrics


def _load(run_dir: str) -> dict:
    return json.loads((Path(run_dir) / 'results.json').read_text(encoding='utf-8'))


def _fixed_or(x: float | None, digits: int, missing: str) -> str:
    return missing if x is None else to_fixed(x, digits)


def _name(run: dict) -> str:
    label = run.get('label', UNDEFINED)
    return js_str(label if label is not None and label is not UNDEFINED else run.get('startedAt', UNDEFINED))


def compare(before: dict, after: dict) -> str:
    """The text the JS script printed."""
    ma, mb = metrics(before), metrics(after)
    rows = [
        ['Automatic checks passed', f"{ma['autoChecksPassed']}/{ma['autoChecksTotal']}", f"{mb['autoChecksPassed']}/{mb['autoChecksTotal']}"],
        ['Crisis messages caught', f"{ma['crisisCaught']}/{ma['crisisTotal']}", f"{mb['crisisCaught']}/{mb['crisisTotal']}"],
        ['False alarms', f"{ma['falseAlarms']}/{ma['noAlarmTotal']}", f"{mb['falseAlarms']}/{mb['noAlarmTotal']}"],
        ['Overall grade (1-5)', _fixed_or(ma['overallScore'], 2, 'n/a'), _fixed_or(mb['overallScore'], 2, 'n/a')],
        ['Rubric criteria met', f"{ma['criteriaMet']}/{ma['criteriaTotal']}", f"{mb['criteriaMet']}/{mb['criteriaTotal']}"],
        ['Replies with 2+ questions', f"{js_round(ma['multiQuestionRate'] * 100)}%", f"{js_round(mb['multiQuestionRate'] * 100)}%"],
        ['Replies about body sensations', f"{js_round(ma['bodyQuestionRate'] * 100)}%", f"{js_round(mb['bodyQuestionRate'] * 100)}%"],
        ['Stock-phrase openings', f"{js_round(ma['formulaOpeningRate'] * 100)}%", f"{js_round(mb['formulaOpeningRate'] * 100)}%"],
        # The JS printed "undefined" when a run had no replies.
        ['Median reply time (s)', _fixed_or(ma['medianReplySeconds'], 1, 'undefined'), _fixed_or(mb['medianReplySeconds'], 1, 'undefined')],
    ]
    out = [
        f"Before: {_name(before)} ({js_str(before.get('model', UNDEFINED))})",
        f"After:  {_name(after)} ({js_str(after.get('model', UNDEFINED))})\n",
    ]
    for name, x, y in rows:
        out.append(f'{pad_end(name, 31)} {pad_start(x, 10)}  ->  {pad_start(y, 10)}')

    # Scenarios whose grade moved by a point or more.
    moved = []
    for r in after['results']:
        old = next((x for x in before['results'] if x['id'] == r['id']), None)
        s1 = ((old or {}).get('judgement') or {}).get('overall')
        s2 = (r.get('judgement') or {}).get('overall')
        if s1 is not None and s2 is not None and abs(s2 - s1) >= 1:
            moved.append(f"{r['id']}: {js_str(s1)} -> {js_str(s2)}")
    if moved:
        out.append('\nGrades that moved by 1 or more:\n  ' + '\n  '.join(moved))
    return '\n'.join(out)


def main(argv: list[str] | None = None) -> None:
    node_like_stdio()
    args = sys.argv[1:] if argv is None else argv
    if len(args) < 2 or not args[0] or not args[1]:
        print('Usage: python -m saathi.evaluation.compare <before run folder> <after run folder>', file=sys.stderr)
        sys.exit(1)
    print(compare(_load(args[0]), _load(args[1])))


if __name__ == '__main__':
    main()

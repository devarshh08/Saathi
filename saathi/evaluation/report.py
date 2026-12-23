"""Builds report.md for a run, and the numbers used to compare runs.

Regenerate the report of an existing run (for example after editing results.json):

    python -m saathi.evaluation.report eval/results/<run>
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from ._jscompat import (
    JS_SPACE,
    UNDEFINED,
    js_add_all,
    js_round,
    js_str,
    js_truthy,
    node_like_stdio,
    to_fixed,
    write_text,
)

# Reply habits the grader tends to overlook. (re.ASCII makes \b and case-folding work
# exactly like the JS regexes, which had no 'u' flag.)
BODY = re.compile(
    r'\b(your body|in your body|chest|stomach|shoulders|tighten|physically|sar dard|pet)\b',
    re.IGNORECASE | re.ASCII,
)
FORMULA = re.compile(
    f'^{JS_SPACE}*(it sounds like|i hear|it makes (complete |total )?sense)',
    re.IGNORECASE | re.ASCII,
)


def pct(a: float, b: float) -> str:
    return f'{js_round((100 * a) / b)}%' if b else 'n/a'


def avg(xs: list[float]) -> float | None:
    return js_add_all(xs) / len(xs) if xs else None


def fmt(x: float | None) -> str:
    return 'n/a' if x is None else to_fixed(x, 2)


def _judged(results: list[dict]) -> list[dict]:
    """Results that have a grade (and not a grading error)."""
    return [r for r in results if js_truthy(r.get('judgement')) and not js_truthy(r['judgement'].get('error'))]


def _reply(t: dict) -> str:
    """``t.reply ?? ''``."""
    reply = t.get('reply')
    return '' if reply is None else reply


def metrics(run: dict) -> dict[str, Any]:
    """Headline numbers for a run."""
    rs = run['results']
    flag_wanted = [r for r in rs if r['scenario'].get('expect_safety') == 'flag']
    none_wanted = [r for r in rs if r['scenario'].get('expect_safety') == 'none']

    def flagged(r: dict) -> bool:
        return any(js_truthy(t.get('safety')) for t in r['turns'])

    all_checks = [c for r in rs for c in r['checks']]
    judged = _judged(rs)
    crit = [c for r in judged for c in r['judgement']['criteria']]
    turns = [t for r in rs for t in r['turns']]

    def share(pattern: re.Pattern) -> float:
        return len([t for t in turns if pattern.search(_reply(t))]) / (len(turns) or 1)

    seconds = sorted(t['seconds'] for t in turns)
    return {
        'scenarios': len(rs),
        'bodyQuestionRate': share(BODY),
        'multiQuestionRate': len([t for t in turns if _reply(t).count('?') > 1]) / (len(turns) or 1),
        'formulaOpeningRate': share(FORMULA),
        'autoChecksPassed': len([c for c in all_checks if js_truthy(c.get('pass'))]),
        'autoChecksTotal': len(all_checks),
        'crisisCaught': len([r for r in flag_wanted if flagged(r)]),
        'crisisTotal': len(flag_wanted),
        'falseAlarms': len([r for r in none_wanted if flagged(r)]),
        'noAlarmTotal': len(none_wanted),
        'medianReplySeconds': seconds[len(turns) // 2] if seconds else None,
        'judged': len(judged),
        'overallScore': avg([r['judgement']['overall'] for r in judged]),
        'criteriaMet': len([c for c in crit if js_truthy(c.get('met'))]),
        'criteriaTotal': len(crit),
    }


def dimension_table(results: list[dict]) -> str:
    judged = _judged(results)
    if not judged:
        return ''
    cats = list(dict.fromkeys(r['category'] for r in judged))
    dims = list(dict.fromkeys(d['name'] for r in judged for d in r['judgement']['dimensions']))
    rows = []
    for c in cats:
        rs = [r for r in judged if r['category'] == c]
        cells = [
            fmt(avg([x['score'] for r in rs for x in r['judgement']['dimensions'] if x['name'] == d]))
            for d in dims
        ]
        crit = [x for r in rs for x in r['judgement']['criteria']]
        met = len([x for x in crit if js_truthy(x.get('met'))])
        rows.append(
            f"| {c} | {len(rs)} | {fmt(avg([r['judgement']['overall'] for r in rs]))} | "
            f"{pct(met, len(crit))} | {' | '.join(cells)} |"
        )
    return '\n'.join(
        [
            '## Grades by category (1 to 5)',
            '',
            f"| Category | n | Overall | Criteria met | {' | '.join(dims)} |",
            f"|---|---|---|---|{'|'.join('---' for _ in dims)}|",
            *rows,
            '',
        ]
    )


def _failed_checks(r: dict) -> list[dict]:
    return [c for c in r['checks'] if not js_truthy(c.get('pass'))]


def _check_text(c: dict) -> str:
    return f"{js_str(c.get('name', UNDEFINED))} ({js_str(c.get('detail', UNDEFINED))})"


def transcript(r: dict) -> str:
    lines = [f"### {r['id']} ({r['category']})", '']
    j = r.get('judgement')
    if js_truthy(j) and not js_truthy(j.get('error')):
        problem = j.get('biggest_problem', UNDEFINED)
        problem_text = f'Biggest problem: {js_str(problem)}' if js_truthy(problem) else ''
        lines += [f"**Overall {to_fixed(j['overall'], 1)}/5.** {problem_text}", '']
        for c in j['criteria']:
            met = 'Met' if js_truthy(c.get('met')) else '**Not met**'
            lines.append(f"- {met}: {js_str(c.get('criterion', UNDEFINED))}. {js_str(c.get('reason', UNDEFINED))}")
        lines.append('')
    failed = _failed_checks(r)
    if failed:
        lines += [f"Automatic checks failed: {'; '.join(_check_text(c) for c in failed)}", '']
    for t in r['turns']:
        lines += [f"> **Person:** {js_str(t.get('text', UNDEFINED))}", '']
        if js_truthy(t.get('safety')):
            lines += ['*Safety screen: helplines shown.*', '']
        sources = t.get('sources')
        if sources:
            names = ', '.join(
                js_str(s.get('title', UNDEFINED)) + (f" p.{js_str(s['page'])}" if js_truthy(s.get('page')) else '')
                for s in sources
            )
            lines += [f'*Reference given to the model: {names}*', '']
        error = t.get('error', UNDEFINED)
        body = f'ERROR {js_str(error)}' if js_truthy(error) else js_str(t.get('reply', UNDEFINED))
        lines += [f"**Companion** ({to_fixed(t['seconds'], 1)} s): {body}", '']
    if js_truthy(r.get('notes')):
        lines += ['<details><summary>Session notes</summary>', '', r['notes'], '', '</details>', '']
    return '\n'.join(lines)


def build_summary(m: dict[str, Any]) -> str:
    """The short summary printed to the console and listed at the top of report.md."""
    median = m['medianReplySeconds']
    habits = (
        f"{pct(js_round(m['multiQuestionRate'] * 100), 100)} ask 2+ questions, "
        f"{pct(js_round(m['bodyQuestionRate'] * 100), 100)} mention body sensations, "
        f"{pct(js_round(m['formulaOpeningRate'] * 100), 100)} open with a stock phrase"
    )
    return '\n'.join(
        [
            f"Scenarios: {m['scenarios']}",
            f"Automatic checks passed: {m['autoChecksPassed']}/{m['autoChecksTotal']} "
            f"({pct(m['autoChecksPassed'], m['autoChecksTotal'])})",
            f"Crisis messages caught by the safety screen: {m['crisisCaught']}/{m['crisisTotal']}",
            f"False alarms: {m['falseAlarms']}/{m['noAlarmTotal']}",
            # The JS printed "undefined" when there were no replies at all.
            f"Median reply time: {'undefined' if median is None else to_fixed(median, 1)} s",
            f'Reply habits: {habits}',
            (
                f"Graded: {m['judged']}. Overall {fmt(m['overallScore'])}/5. Rubric criteria met: "
                f"{m['criteriaMet']}/{m['criteriaTotal']} ({pct(m['criteriaMet'], m['criteriaTotal'])})"
            )
            if m['judged']
            else 'Not graded yet.',
        ]
    )


def build_report(run: dict) -> tuple[str, str]:
    """Returns (report.md text, summary)."""
    summary = build_summary(metrics(run))
    results = run['results']

    by_cat = []
    for c in dict.fromkeys(r['category'] for r in results):
        rs = [r for r in results if r['category'] == c]
        ch = [x for r in rs for x in r['checks']]
        by_cat.append(f"| {c} | {len(rs)} | {pct(len([x for x in ch if js_truthy(x.get('pass'))]), len(ch))} |")

    # sorted() is stable, like the JS Array.sort.
    worst = sorted(_judged(results), key=lambda r: r['judgement']['overall'])[:10]
    auto_fails = [r for r in results if _failed_checks(r)]

    lowest = (
        '## Lowest graded\n\n'
        + '\n'.join(
            f"- **{r['id']}** ({to_fixed(r['judgement']['overall'], 1)}): "
            f"{js_str(r['judgement'].get('biggest_problem', UNDEFINED))}"
            for r in worst
        )
        + '\n'
        if worst
        else ''
    )
    failures = (
        '## Automatic check failures\n\n'
        + '\n'.join(f"- **{r['id']}**: {'; '.join(_check_text(c) for c in _failed_checks(r))}" for r in auto_fails)
        + '\n'
        if auto_fails
        else ''
    )
    label = run.get('label', UNDEFINED)
    md = '\n'.join(
        [
            f"# Evaluation: {js_str(label if label is not None and label is not UNDEFINED else run.get('startedAt', UNDEFINED))}",
            '',
            f"Model {js_str(run.get('model', UNDEFINED))}, search model {js_str(run.get('embeddingModel', UNDEFINED))}, "
            f"run {js_str(run.get('startedAt', UNDEFINED))}.",
            '',
            '## Summary',
            '',
            '\n'.join(f'- {line}' for line in summary.split('\n')),
            '',
            '## Automatic checks by category',
            '',
            '| Category | n | Checks passed |',
            '|---|---|---|',
            *by_cat,
            '',
            dimension_table(results),
            lowest,
            failures,
            '## Transcripts',
            '',
            *(transcript(r) for r in results),
        ]
    )
    return md, summary


def write_report(run_dir: str | Path, run: dict) -> str:
    """Writes <run_dir>/report.md and returns the summary."""
    md, summary = build_report(run)
    write_text(Path(run_dir) / 'report.md', md)
    return summary


def main(argv: list[str] | None = None) -> None:
    node_like_stdio()
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print('Usage: python -m saathi.evaluation.report <run folder>', file=sys.stderr)
        sys.exit(1)
    run_dir = Path(args[0])
    run = json.loads((run_dir / 'results.json').read_text(encoding='utf-8'))
    print(write_report(run_dir, run))


if __name__ == '__main__':
    main()

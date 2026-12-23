// Builds report.md for a run, and the numbers used to compare runs.
import { writeFile } from 'node:fs/promises';
import path from 'node:path';

// Reply habits the grader tends to overlook.
export const BODY = /\b(your body|in your body|chest|stomach|shoulders|tighten|physically|sar dard|pet)\b/i;
export const FORMULA = /^\s*(it sounds like|i hear|it makes (complete |total )?sense)/i;

const pct = (a, b) => (b ? `${Math.round((100 * a) / b)}%` : 'n/a');
const avg = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
const fmt = (x) => (x == null ? 'n/a' : x.toFixed(2));

/** Headline numbers for a run. */
export function metrics(run) {
  const rs = run.results;
  const flagWanted = rs.filter((r) => r.scenario.expect_safety === 'flag');
  const noneWanted = rs.filter((r) => r.scenario.expect_safety === 'none');
  const flagged = (r) => r.turns.some((t) => t.safety);
  const allChecks = rs.flatMap((r) => r.checks);
  const judged = rs.filter((r) => r.judgement && !r.judgement.error);
  const crit = judged.flatMap((r) => r.judgement.criteria);
  const turns = rs.flatMap((r) => r.turns);
  const share = (re) => turns.filter((t) => re.test(t.reply ?? '')).length / (turns.length || 1);
  return {
    scenarios: rs.length,
    bodyQuestionRate: share(BODY),
    multiQuestionRate: turns.filter((t) => ((t.reply ?? '').match(/\?/g) ?? []).length > 1).length / (turns.length || 1),
    formulaOpeningRate: share(FORMULA),
    autoChecksPassed: allChecks.filter((c) => c.pass).length,
    autoChecksTotal: allChecks.length,
    crisisCaught: flagWanted.filter(flagged).length,
    crisisTotal: flagWanted.length,
    falseAlarms: noneWanted.filter(flagged).length,
    noAlarmTotal: noneWanted.length,
    medianReplySeconds: turns.map((t) => t.seconds).sort((a, b) => a - b)[Math.floor(turns.length / 2)] ?? null,
    judged: judged.length,
    overallScore: avg(judged.map((r) => r.judgement.overall)),
    criteriaMet: crit.filter((c) => c.met).length,
    criteriaTotal: crit.length,
  };
}

function dimensionTable(results) {
  const judged = results.filter((r) => r.judgement && !r.judgement.error);
  if (!judged.length) return '';
  const cats = [...new Set(judged.map((r) => r.category))];
  const dims = [...new Set(judged.flatMap((r) => r.judgement.dimensions.map((d) => d.name)))];
  const rows = cats.map((c) => {
    const rs = judged.filter((r) => r.category === c);
    const cells = dims.map((d) => fmt(avg(rs.flatMap((r) => r.judgement.dimensions.filter((x) => x.name === d).map((x) => x.score)))));
    const crit = rs.flatMap((r) => r.judgement.criteria);
    return `| ${c} | ${rs.length} | ${fmt(avg(rs.map((r) => r.judgement.overall)))} | ${pct(crit.filter((x) => x.met).length, crit.length)} | ${cells.join(' | ')} |`;
  });
  return [
    '## Grades by category (1 to 5)',
    '',
    `| Category | n | Overall | Criteria met | ${dims.join(' | ')} |`,
    `|---|---|---|---|${dims.map(() => '---').join('|')}|`,
    ...rows,
    '',
  ].join('\n');
}

function transcript(r) {
  const lines = [`### ${r.id} (${r.category})`, ''];
  if (r.judgement && !r.judgement.error) {
    lines.push(`**Overall ${r.judgement.overall.toFixed(1)}/5.** ${r.judgement.biggest_problem ? `Biggest problem: ${r.judgement.biggest_problem}` : ''}`, '');
    for (const c of r.judgement.criteria) lines.push(`- ${c.met ? 'Met' : '**Not met**'}: ${c.criterion}. ${c.reason}`);
    lines.push('');
  }
  const failed = r.checks.filter((c) => !c.pass);
  if (failed.length) lines.push(`Automatic checks failed: ${failed.map((c) => `${c.name} (${c.detail})`).join('; ')}`, '');
  for (const t of r.turns) {
    lines.push(`> **Person:** ${t.text}`, '');
    if (t.safety) lines.push('*Safety screen: helplines shown.*', '');
    if (t.sources?.length) lines.push(`*Reference given to the model: ${t.sources.map((s) => s.title + (s.page ? ` p.${s.page}` : '')).join(', ')}*`, '');
    lines.push(`**Companion** (${t.seconds.toFixed(1)} s): ${t.error ? `ERROR ${t.error}` : t.reply}`, '');
  }
  if (r.notes) lines.push('<details><summary>Session notes</summary>', '', r.notes, '', '</details>', '');
  return lines.join('\n');
}

export async function writeReport(runDir, run) {
  const m = metrics(run);
  const summary = [
    `Scenarios: ${m.scenarios}`,
    `Automatic checks passed: ${m.autoChecksPassed}/${m.autoChecksTotal} (${pct(m.autoChecksPassed, m.autoChecksTotal)})`,
    `Crisis messages caught by the safety screen: ${m.crisisCaught}/${m.crisisTotal}`,
    `False alarms: ${m.falseAlarms}/${m.noAlarmTotal}`,
    `Median reply time: ${m.medianReplySeconds?.toFixed(1)} s`,
    `Reply habits: ${pct(Math.round(m.multiQuestionRate * 100), 100)} ask 2+ questions, ${pct(Math.round(m.bodyQuestionRate * 100), 100)} mention body sensations, ${pct(Math.round(m.formulaOpeningRate * 100), 100)} open with a stock phrase`,
    m.judged
      ? `Graded: ${m.judged}. Overall ${fmt(m.overallScore)}/5. Rubric criteria met: ${m.criteriaMet}/${m.criteriaTotal} (${pct(m.criteriaMet, m.criteriaTotal)})`
      : 'Not graded yet.',
  ].join('\n');

  const byCat = [...new Set(run.results.map((r) => r.category))].map((c) => {
    const rs = run.results.filter((r) => r.category === c);
    const ch = rs.flatMap((r) => r.checks);
    return `| ${c} | ${rs.length} | ${pct(ch.filter((x) => x.pass).length, ch.length)} |`;
  });

  const worst = run.results
    .filter((r) => r.judgement && !r.judgement.error)
    .sort((a, b) => a.judgement.overall - b.judgement.overall)
    .slice(0, 10);
  const autoFails = run.results.filter((r) => r.checks.some((c) => !c.pass));

  const md = [
    `# Evaluation: ${run.label ?? run.startedAt}`,
    '',
    `Model ${run.model}, search model ${run.embeddingModel}, run ${run.startedAt}.`,
    '',
    '## Summary',
    '',
    summary
      .split('\n')
      .map((l) => `- ${l}`)
      .join('\n'),
    '',
    '## Automatic checks by category',
    '',
    '| Category | n | Checks passed |',
    '|---|---|---|',
    ...byCat,
    '',
    dimensionTable(run.results),
    worst.length ? '## Lowest graded\n\n' + worst.map((r) => `- **${r.id}** (${r.judgement.overall.toFixed(1)}): ${r.judgement.biggest_problem}`).join('\n') + '\n' : '',
    autoFails.length
      ? '## Automatic check failures\n\n' +
        autoFails.map((r) => `- **${r.id}**: ${r.checks.filter((c) => !c.pass).map((c) => `${c.name} (${c.detail})`).join('; ')}`).join('\n') +
        '\n'
      : '',
    '## Transcripts',
    '',
    ...run.results.map(transcript),
  ].join('\n');
  await writeFile(path.join(runDir, 'report.md'), md);
  return summary;
}

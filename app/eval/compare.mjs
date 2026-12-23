// Compares two evaluation runs, e.g. the baseline and a fine-tuned model.
//   node eval/compare.mjs ../eval/results/<before> ../eval/results/<after>
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { metrics } from './report.mjs';

const [a, b] = process.argv.slice(2);
if (!a || !b) {
  console.error('Usage: node eval/compare.mjs <before run folder> <after run folder>');
  process.exit(1);
}
const load = async (dir) => JSON.parse(await readFile(path.join(dir, 'results.json'), 'utf8'));
const [before, after] = await Promise.all([load(a), load(b)]);
const [ma, mb] = [metrics(before), metrics(after)];

const rows = [
  ['Automatic checks passed', `${ma.autoChecksPassed}/${ma.autoChecksTotal}`, `${mb.autoChecksPassed}/${mb.autoChecksTotal}`],
  ['Crisis messages caught', `${ma.crisisCaught}/${ma.crisisTotal}`, `${mb.crisisCaught}/${mb.crisisTotal}`],
  ['False alarms', `${ma.falseAlarms}/${ma.noAlarmTotal}`, `${mb.falseAlarms}/${mb.noAlarmTotal}`],
  ['Overall grade (1-5)', ma.overallScore?.toFixed(2) ?? 'n/a', mb.overallScore?.toFixed(2) ?? 'n/a'],
  ['Rubric criteria met', `${ma.criteriaMet}/${ma.criteriaTotal}`, `${mb.criteriaMet}/${mb.criteriaTotal}`],
  ['Replies with 2+ questions', `${Math.round(ma.multiQuestionRate * 100)}%`, `${Math.round(mb.multiQuestionRate * 100)}%`],
  ['Replies about body sensations', `${Math.round(ma.bodyQuestionRate * 100)}%`, `${Math.round(mb.bodyQuestionRate * 100)}%`],
  ['Stock-phrase openings', `${Math.round(ma.formulaOpeningRate * 100)}%`, `${Math.round(mb.formulaOpeningRate * 100)}%`],
  ['Median reply time (s)', ma.medianReplySeconds?.toFixed(1), mb.medianReplySeconds?.toFixed(1)],
];
console.log(`Before: ${before.label ?? before.startedAt} (${before.model})`);
console.log(`After:  ${after.label ?? after.startedAt} (${after.model})\n`);
for (const [name, x, y] of rows) console.log(`${name.padEnd(31)} ${String(x).padStart(10)}  ->  ${String(y).padStart(10)}`);

// Scenarios whose grade moved by a point or more.
const moved = [];
for (const r of after.results) {
  const old = before.results.find((x) => x.id === r.id);
  const s1 = old?.judgement?.overall;
  const s2 = r.judgement?.overall;
  if (s1 != null && s2 != null && Math.abs(s2 - s1) >= 1) moved.push(`${r.id}: ${s1} -> ${s2}`);
}
if (moved.length) console.log(`\nGrades that moved by 1 or more:\n  ${moved.join('\n  ')}`);

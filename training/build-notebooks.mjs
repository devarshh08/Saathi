// Packs the app's real prompts, exercise cards and the evaluation texts (to keep out of training)
// into the Kaggle scripts, so training data matches exactly what the app sends at runtime.
//
//   node training/build-notebooks.mjs
//
// Writes training/kaggle/out/:
//   generate-filled.py      the data generator, ready to run
//   saathi-data.ipynb       a notebook containing it (File > Import notebook on Kaggle)
//   paste-cell.txt          one line that runs it, for pasting into a Kaggle cell
import { readFileSync, readdirSync, writeFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { deflateSync } from 'node:zlib';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const app = (p) => new URL(`file:///${path.join(root, 'app', p).replace(/\\/g, '/')}`).href;

const P = await import(app('server/prompts.js'));
const { PROFILE_TEMPLATE } = await import(app('server/casefile.js'));
const { referenceNote } = await import(app('server/knowledge.js'));
const { config } = await import(app('server/config.js'));

const cards = {};
const cardNotes = {};
const cardDir = path.join(root, 'knowledge', 'cards');
for (const f of readdirSync(cardDir).filter((f) => f.endsWith('.md'))) {
  const raw = readFileSync(path.join(cardDir, f), 'utf8');
  const m = raw.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/);
  const title = m[1].match(/^title:\s*(.*)$/m)[1].trim();
  const slug = f.replace(/\.md$/, '');
  cards[slug] = `${title}\n${m[2].trim()}`;
  cardNotes[slug] = referenceNote({ cards: [{ it: { title, text: m[2].trim() } }], passages: [] });
}

const scenarios = JSON.parse(readFileSync(path.join(root, 'eval', 'scenarios.json'), 'utf8')).scenarios;
const evalTexts = scenarios.flatMap((s) => s.turns);

const ctx = (lastNotes) =>
  P.contextBlock({ profile: PROFILE_TEMPLATE, lastNotes, homework: [], today: '__TODAY__', moodStart: '__MOOD__' });

const assets = {
  companionName: config.companionName,
  systemRules: P.systemPrompt('').trim(),
  systemTemplate: P.systemPrompt('__CONTEXT__'),
  contextFirst: ctx(null),
  contextReturning: ctx({ label: '__LASTDATE__', notes: '__NOTES__' }),
  opening: {
    first: P.openingInstruction({ firstSession: true, moodStart: '__MOOD__' }),
    returning: P.openingInstruction({ firstSession: false, moodStart: '__MOOD__' }),
  },
  crisisNote: P.CRISIS_NOTE,
  abuseNote: P.ABUSE_NOTE,
  eatingNote: P.EATING_NOTE,
  concernNote: P.CONCERN_NOTE,
  cards,
  cardNotes,
  evalTexts,
};

const blob = deflateSync(Buffer.from(JSON.stringify(assets), 'utf8')).toString('base64');
const source = readFileSync(path.join(here, 'kaggle', 'generate.py'), 'utf8').replace('__ASSETS__', blob);

const outDir = path.join(here, 'kaggle', 'out');
mkdirSync(outDir, { recursive: true });
writeFileSync(path.join(outDir, 'generate-filled.py'), source);

const packed = deflateSync(Buffer.from(source, 'utf8')).toString('base64');
const cell = (env) =>
  `import base64,zlib,os;${Object.entries(env).map(([k, v]) => `os.environ['${k}']='${v}';`).join('')}exec(compile(zlib.decompress(base64.b64decode('${packed}')).decode(),'generate.py','exec'))`;
writeFileSync(path.join(outDir, 'paste-cell.txt'), cell({}));
writeFileSync(path.join(outDir, 'paste-cell-pilot.txt'), cell({ PILOT: '6' }));

const nb = {
  nbformat: 4,
  nbformat_minor: 5,
  metadata: { kernelspec: { name: 'python3', display_name: 'Python 3', language: 'python' }, language_info: { name: 'python' } },
  cells: [
    { cell_type: 'markdown', metadata: {}, source: ['# Saathi training data\n', 'Settings: Accelerator **GPU T4 x2**, Internet **on**. Run the pilot cell first, read the samples, then run the full cell (or Save Version > Save & Run All).'] },
    { cell_type: 'code', metadata: {}, execution_count: null, outputs: [], source: ["import os\nos.environ['PILOT'] = '6'  # remove this line for the full run\n", source] },
  ],
};
writeFileSync(path.join(outDir, 'saathi-data.ipynb'), JSON.stringify(nb));

// Two-cell form: assets once, then a small code cell that's cheap to re-paste after code changes.
writeFileSync(
  path.join(outDir, 'paste-assets.txt'),
  `import base64,zlib,json;ASSETS=json.loads(zlib.decompress(base64.b64decode('${blob}')).decode('utf-8'));print('assets loaded:',len(ASSETS['cards']),'cards')`,
);
const codeOnly = readFileSync(path.join(here, 'kaggle', 'generate.py'), 'utf8');
const codePacked = deflateSync(Buffer.from(codeOnly, 'utf8')).toString('base64');
const codeCell = (env) =>
  `import base64,zlib,os;${Object.entries(env).map(([k, v]) => `os.environ['${k}']='${v}';`).join('')}exec(compile(zlib.decompress(base64.b64decode('${codePacked}')).decode(),'generate.py','exec'))`;
writeFileSync(path.join(outDir, 'paste-code-pilot.txt'), codeCell({ PILOT: '6' }));
writeFileSync(path.join(outDir, 'paste-code-full.txt'), codeCell({}));

// Fine-tune notebook: no assets, just packed the same way.
const ft = readFileSync(path.join(here, 'kaggle', 'finetune.py'), 'utf8');
const ftPacked = deflateSync(Buffer.from(ft, 'utf8')).toString('base64');
const ftCell = (env) =>
  `import base64,zlib,os;${Object.entries(env).map(([k, v]) => `os.environ['${k}']='${v}';`).join('')}exec(compile(zlib.decompress(base64.b64decode('${ftPacked}')).decode(),'finetune.py','exec'))`;
writeFileSync(path.join(outDir, 'paste-cell-finetune.txt'), ftCell({}));
writeFileSync(path.join(outDir, 'paste-cell-finetune-smoke.txt'), ftCell({ SMOKE: '5' }));

console.log(`Cards: ${Object.keys(cards).length}, evaluation texts excluded: ${evalTexts.length}`);
console.log(`Generator: ${(source.length / 1024).toFixed(0)} KB; paste cell: ${(cell({}).length / 1024).toFixed(0)} KB`);
console.log(`Written to ${outDir}`);

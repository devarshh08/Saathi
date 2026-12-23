// The case file: plain Markdown files in therapist-data/ that you can open and read.
//
//   profile.md            who you are, goals, patterns, what helps (rewritten after each session)
//   profile.previous.md   the version before the last rewrite, in case something got lost
//   homework.md           things you agreed to try, as a checklist
//   mood.csv              mood at the start and end of each session
//   sessions/<id>.md      full transcript of each session
//   notes/<id>.md         the companion's notes on each session
import fs from 'node:fs/promises';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { DATA_DIR } from './config.js';

// The data folder can change while the app runs (the desktop app lets you choose or move it),
// so every path is worked out from the current folder rather than fixed at start-up.
let dataDir = DATA_DIR;
export const getDataDir = () => dataDir;
export function setDataDir(dir) {
  dataDir = path.resolve(dir);
}
const P = {
  get sessions() { return path.join(dataDir, 'sessions'); },
  get notes() { return path.join(dataDir, 'notes'); },
  get profile() { return path.join(dataDir, 'profile.md'); },
  get profilePrev() { return path.join(dataDir, 'profile.previous.md'); },
  get homework() { return path.join(dataDir, 'homework.md'); },
  get mood() { return path.join(dataDir, 'mood.csv'); },
};

export const PROFILE_HEADINGS = [
  'About',
  'What brings them here',
  'Goals',
  'Patterns noticed',
  'What helps',
  "What doesn't help",
  'Important history',
  'Safety notes',
];

export const PROFILE_TEMPLATE =
  '# Profile\n\n' +
  PROFILE_HEADINGS.map((h) => `## ${h}\n${h === 'Safety notes' ? 'None recorded.' : 'Not known yet.'}\n`).join('\n');

const DATA_README = `# Your case file

Everything the companion knows about you lives in this folder, as plain text you can read and edit.

- profile.md: who you are, your goals, patterns, what helps. Updated after every session.
- profile.previous.md: the profile before the last update.
- homework.md: things you agreed to try between sessions.
- mood.csv: your mood at the start and end of each session.
- sessions/: full transcripts.
- notes/: the companion's notes after each session.

Nothing here leaves your computer. To start over, delete this folder.
`;

export function ensureCaseFile() {
  for (const dir of [dataDir, P.sessions, P.notes]) mkdirSync(dir, { recursive: true });
  if (!existsSync(P.profile)) writeFileSync(P.profile, PROFILE_TEMPLATE);
  if (!existsSync(P.homework)) {
    writeFileSync(P.homework, '# Homework\n\nThings you agreed to try between sessions.\n\n');
  }
  if (!existsSync(P.mood)) writeFileSync(P.mood, 'session,date,mood_start,mood_end\n');
  const readme = path.join(dataDir, 'README.md');
  if (!existsSync(readme)) writeFileSync(readme, DATA_README);
}

// ---------- dates and ids ----------

const pad = (n) => String(n).padStart(2, '0');
export const fmtTime = (d) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
export const fmtDate = (d) =>
  d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });

const ID_RE = /^\d{4}-\d{2}-\d{2}_\d{4}(-\d+)?$/;
export const validId = (id) => typeof id === 'string' && ID_RE.test(id);

function baseId(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}`;
}

export function dateFromId(id) {
  const [day, time] = id.split('_');
  const [y, m, d] = day.split('-').map(Number);
  return new Date(y, m - 1, d, Number(time.slice(0, 2)), Number(time.slice(2, 4)));
}

function sessionPath(id) {
  if (!validId(id)) throw Object.assign(new Error('Unknown session.'), { status: 404 });
  return path.join(P.sessions, `${id}.md`);
}
function notesPath(id) {
  if (!validId(id)) throw Object.assign(new Error('Unknown session.'), { status: 404 });
  return path.join(P.notes, `${id}.md`);
}

// ---------- sessions ----------

const LABELS = { assistant: 'Companion', user: 'You', safety: 'Safety note' };
const ROLES = { Companion: 'assistant', You: 'user', 'Safety note': 'safety' };
const ENTRY_RE = /^### (Companion|You|Safety note) \((\d{2}:\d{2})\)[ \t]*$/gm;

// A message that itself contains "### You (10:00)" must not split the transcript.
const escapeBody = (t) => t.replace(/^###/gm, '\\###');
const unescapeBody = (t) => t.replace(/^\\###/gm, '###');

export async function createSession(moodStart) {
  const now = new Date();
  let id = baseId(now);
  for (let n = 2; existsSync(sessionPath(id)); n++) id = `${baseId(now)}-${n}`;
  const mood = moodStart ? `${moodStart}/10` : 'not given';
  await fs.writeFile(sessionPath(id), `# Session on ${fmtDate(now)} at ${fmtTime(now)}\n\nMood at start: ${mood}\n`);
  return id;
}

export async function appendEntry(id, role, text, when = new Date()) {
  await fs.appendFile(sessionPath(id), `\n### ${LABELS[role]} (${fmtTime(when)})\n\n${escapeBody(text.trim())}\n`);
}

export async function appendMoodEnd(id, mood) {
  await fs.appendFile(sessionPath(id), `\nMood at end: ${mood}/10\n`);
}

export function sessionExists(id) {
  return validId(id) && existsSync(sessionPath(id));
}

export async function readSession(id) {
  const raw = await fs.readFile(sessionPath(id), 'utf8');
  const num = (re) => {
    const m = raw.match(re);
    return m ? Number(m[1]) : null;
  };
  const marks = [];
  for (const m of raw.matchAll(ENTRY_RE)) {
    marks.push({ label: m[1], time: m[2], start: m.index, bodyStart: m.index + m[0].length });
  }
  const entries = marks.map((mk, i) => {
    const end = i + 1 < marks.length ? marks[i + 1].start : raw.length;
    const text = unescapeBody(raw.slice(mk.bodyStart, end).replace(/^Mood at end: .*$/m, '')).trim();
    return { role: ROLES[mk.label], time: mk.time, text };
  });
  return {
    id,
    date: dateFromId(id).toISOString(),
    moodStart: num(/^Mood at start: (\d+)\/10/m),
    moodEnd: num(/^Mood at end: (\d+)\/10/m),
    entries,
    hasNotes: existsSync(notesPath(id)),
  };
}

export async function deleteSession(id) {
  await fs.rm(sessionPath(id), { force: true });
}

export async function listSessionIds() {
  const files = await fs.readdir(P.sessions);
  return files
    .filter((f) => f.endsWith('.md'))
    .map((f) => f.slice(0, -3))
    .filter(validId)
    .sort()
    .reverse();
}

export async function listSessions() {
  const ids = await listSessionIds();
  return Promise.all(
    ids.map(async (id) => {
      const s = await readSession(id);
      const notes = s.hasNotes ? await readNotes(id) : null;
      return {
        id,
        date: s.date,
        moodStart: s.moodStart,
        moodEnd: s.moodEnd,
        hasNotes: s.hasNotes,
        userTurns: s.entries.filter((e) => e.role === 'user').length,
        brief: notes ? extractSection(notes, 'In brief') : null,
      };
    }),
  );
}

// ---------- notes ----------

export async function writeNotes(id, markdown) {
  await fs.writeFile(notesPath(id), markdown.trim() + '\n');
}

export async function readNotes(id) {
  return existsSync(notesPath(id)) ? fs.readFile(notesPath(id), 'utf8') : null;
}

/** Notes from the most recent finished session, optionally skipping one id. */
export async function latestNotes(exceptId) {
  for (const id of await listSessionIds()) {
    if (id === exceptId) continue;
    const notes = await readNotes(id);
    if (notes) return { id, notes };
  }
  return null;
}

/** Text under "## heading" up to the next "## ". */
export function extractSection(md, heading) {
  const lines = md.split(/\r?\n/);
  const want = heading.toLowerCase();
  const start = lines.findIndex((l) => /^##\s/.test(l) && l.replace(/^##\s+/, '').trim().toLowerCase() === want);
  if (start < 0) return null;
  const out = [];
  for (const line of lines.slice(start + 1)) {
    if (/^##?\s/.test(line)) break;
    out.push(line);
  }
  return out.join('\n').trim() || null;
}

// ---------- profile ----------

export const readProfile = () => fs.readFile(P.profile, 'utf8');

export async function writeProfile(markdown) {
  await fs.copyFile(P.profile, P.profilePrev);
  await fs.writeFile(P.profile, markdown.trim() + '\n');
}

// ---------- homework ----------

const HW_RE = /^- \[( |x|X)\] (.*)$/;

export async function readHomework() {
  const raw = await fs.readFile(P.homework, 'utf8');
  const items = [];
  raw.split(/\r?\n/).forEach((line, i) => {
    const m = line.match(HW_RE);
    if (m) items.push({ line: i, done: m[1] !== ' ', text: m[2] });
  });
  return items;
}

export async function addHomework(items, fromLabel) {
  if (!items.length) return;
  let raw = await fs.readFile(P.homework, 'utf8');
  if (!raw.endsWith('\n')) raw += '\n';
  raw += items.map((t) => `- [ ] ${t} (from ${fromLabel})`).join('\n') + '\n';
  await fs.writeFile(P.homework, raw);
}

export async function setHomeworkDone(line, done) {
  const lines = (await fs.readFile(P.homework, 'utf8')).split(/\r?\n/);
  const m = Number.isInteger(line) ? lines[line]?.match(HW_RE) : null;
  if (!m) throw Object.assign(new Error('That homework item no longer exists.'), { status: 404 });
  lines[line] = `- [${done ? 'x' : ' '}] ${m[2]}`;
  await fs.writeFile(P.homework, lines.join('\n'));
}

// ---------- mood ----------

export async function appendMood(id, start, end) {
  const day = id.slice(0, 10);
  await fs.appendFile(P.mood, `${id},${day},${start ?? ''},${end ?? ''}\n`);
}

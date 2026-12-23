// Searches the knowledge index (built by `npm run kb`) for technique cards and
// manual passages that fit what the person is talking about.
//
// Ranking: meaning (embedding cosine similarity) plus a small keyword (BM25) bonus.
import { existsSync, readFileSync } from 'node:fs';
import { config, INDEX_FILE } from './config.js';
import { asQuery, dot, embed, fromBase64 } from './embed.js';

// Tuned against sample messages (see kb/probe.mjs). Raise to inject less often.
// Right cards scored 0.37-0.61, small talk under 0.2. Useful passages scored 0.45+.
export const THRESHOLDS = { card: 0.36, secondCardWithin: 0.05, passage: 0.45 };
const KEYWORD_WEIGHT = 0.08;

const STOP = new Set(
  'a an and are as at be but by for from has have he her his i if in is it its me my of on or our she so that the their them they this to was we were what when which who will with you your not do does did just very really can could would should about into than then there these those been being am im ive dont cant feel feeling like get got'.split(
    ' ',
  ),
);
const tokenize = (t) => (t.toLowerCase().match(/[a-z][a-z'-]+/g) ?? []).filter((w) => w.length > 2 && !STOP.has(w));

let index = null;

export function loadIndex() {
  if (!existsSync(INDEX_FILE)) {
    index = null;
    return null;
  }
  const raw = JSON.parse(readFileSync(INDEX_FILE, 'utf8'));
  if (raw.embeddingModel !== config.embeddingModel) {
    console.warn('Knowledge index was built with a different embedding model. Run `npm run kb` again.');
    index = null;
    return null;
  }
  const items = raw.items.map((it) => {
    const tokens = tokenize(`${it.title} ${it.meta?.keywords ?? ''} ${it.text}`);
    const tf = new Map();
    for (const t of tokens) tf.set(t, (tf.get(t) ?? 0) + 1);
    return { ...it, vec: fromBase64(it.vec), tf, len: tokens.length };
  });
  const df = new Map();
  for (const it of items) for (const t of it.tf.keys()) df.set(t, (df.get(t) ?? 0) + 1);
  const avgLen = items.reduce((n, it) => n + it.len, 0) / (items.length || 1);
  index = { items, df, avgLen, sources: raw.sources, builtAt: raw.builtAt };
  return index;
}

export const indexInfo = () =>
  index && {
    builtAt: index.builtAt,
    cards: index.items.filter((i) => i.kind === 'card').length,
    passages: index.items.filter((i) => i.kind === 'passage').length,
    sources: index.sources,
  };

function bm25(item, terms) {
  const N = index.items.length;
  let s = 0;
  for (const t of terms) {
    const f = item.tf.get(t);
    if (!f) continue;
    const idf = Math.log(1 + (N - index.df.get(t) + 0.5) / (index.df.get(t) + 0.5));
    s += (idf * f * 2.2) / (f + 1.2 * (0.25 + 0.75 * (item.len / index.avgLen)));
  }
  return s;
}

/** Scores every item for a query. Returns them best first. */
export async function search(query) {
  if (!index) return [];
  const [qv] = await embed([asQuery(query)]);
  const terms = [...new Set(tokenize(query))];
  const scored = index.items.map((it) => ({ it, cos: dot(qv, it.vec), kw: bm25(it, terms) }));
  const maxKw = Math.max(1e-6, ...scored.map((s) => s.kw));
  for (const s of scored) s.score = s.cos + KEYWORD_WEIGHT * (s.kw / maxKw);
  return scored.sort((a, b) => b.score - a.score);
}

/**
 * Up to two cards (the second only if nearly as good as the first) and at most
 * one passage, each above its threshold.
 */
export async function retrieve(query) {
  const ranked = await search(query);
  const cardHits = ranked.filter((s) => s.it.kind === 'card' && s.score >= THRESHOLDS.card);
  const cards = cardHits.filter((s, i) => i === 0 || (i === 1 && cardHits[0].score - s.score <= THRESHOLDS.secondCardWithin));
  const passages = ranked.filter((s) => s.it.kind === 'passage' && s.score >= THRESHOLDS.passage).slice(0, 1);
  return { cards, passages };
}

/** Just "How to guide it", "Things to say" and "Watch out for", to keep the note short. */
function cardEssentials(text) {
  const keep = ['How to guide it', 'Things to say', 'Watch out for', 'The six steps', 'TIPP', 'DEAR MAN', 'Common traps', 'Key ideas', 'The worry tree', 'Worry time', 'The panic cycle'];
  const sections = text.split(/\n(?=## )/);
  const picked = sections.filter((s) => keep.some((k) => s.startsWith(`## ${k}`)));
  return (picked.length ? picked : sections).join('\n').trim();
}

/** The reference note added (invisibly) to the person's latest message. */
export function referenceNote({ cards, passages }) {
  if (!cards.length && !passages.length) return null;
  const parts = [
    `[Reference material for ${config.companionName}, found automatically, so it may not fit. Use it only if it matches what the person has actually said. The example lines are generic: never bring up topics, people or details from them (such as parents, exams or work) unless the person mentioned them. Don't quote it or mention that you have it, and ask before starting any exercise. Listening and reflecting still come first.]`,
  ];
  for (const c of cards) parts.push(`Technique that may fit: ${c.it.title}\n${cardEssentials(c.it.text)}`);
  for (const p of passages) parts.push(`From the ${p.it.title} (a clinician's manual; adapt, don't copy):\n${p.it.text}`);
  return parts.join('\n\n');
}

export function sourcesFor({ cards, passages }) {
  return [
    ...cards.map((c) => ({ kind: 'card', id: c.it.id, title: c.it.title })),
    ...passages.map((p) => ({ kind: 'passage', title: p.it.title, page: p.it.page })),
  ];
}

export function listCards() {
  if (!index) return [];
  return index.items
    .filter((i) => i.kind === 'card')
    .map((i) => ({ id: i.id, title: i.title, approach: i.meta.approach, useWhen: i.meta.use_when, basedOn: i.meta.based_on, text: i.text }))
    .sort((a, b) => a.title.localeCompare(b.title));
}

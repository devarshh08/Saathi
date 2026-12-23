// Builds the knowledge index: technique cards + passages from manuals and books.
//
//   npm run kb
//
// Reads  knowledge/cards/*.md, knowledge/manuals/<source>/*, knowledge/books/**
// Writes knowledge/index/index.json
// Embeddings already computed for unchanged text are reused, so re-running is quick.
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { mkdir, readdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { config, INDEX_FILE, KNOWLEDGE_DIR } from '../server/config.js';
import { asDocument, embed, fromBase64, toBase64 } from '../server/embed.js';
import { chunkPages, extractPages, isUsefulPassage, parseCard } from './extract.mjs';

const SUPPORTED = new Set(['.pdf', '.epub', '.txt', '.md']);
const slug = (s) => s.toLowerCase().replace(/\.[^.]+$/, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
const hash = (s) => createHash('sha1').update(s).digest('hex');

async function listFiles(dir) {
  if (!existsSync(dir)) return [];
  const out = [];
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...(await listFiles(full)));
    else if (SUPPORTED.has(path.extname(entry.name).toLowerCase())) out.push(full);
  }
  return out;
}

async function main() {
  const sourcesMeta = JSON.parse(await readFile(path.join(KNOWLEDGE_DIR, 'sources.json'), 'utf8'));
  const items = [];
  const sources = [];

  // Technique cards: one item each.
  const cardDir = path.join(KNOWLEDGE_DIR, 'cards');
  for (const file of (await listFiles(cardDir)).sort()) {
    const card = parseCard(await readFile(file, 'utf8'));
    if (!card) {
      console.warn(`Skipped ${path.basename(file)}: no front matter.`);
      continue;
    }
    const whenItHelps = card.body.match(/## When it helps\s+([\s\S]*?)(\n## |$)/)?.[1]?.trim() ?? '';
    items.push({
      id: `card:${slug(path.basename(file))}`,
      kind: 'card',
      source: 'cards',
      title: card.meta.title,
      text: card.body,
      meta: card.meta,
      embedText: `${card.meta.title}. Helps when: ${card.meta.use_when} ${whenItHelps} Related: ${card.meta.keywords}`,
    });
  }
  console.log(`Cards: ${items.length}`);

  // Manuals (one folder per source) and books (any layout).
  const docs = [];
  const manualsDir = path.join(KNOWLEDGE_DIR, 'manuals');
  if (existsSync(manualsDir)) {
    for (const entry of await readdir(manualsDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      for (const file of await listFiles(path.join(manualsDir, entry.name))) {
        docs.push({ file, source: entry.name, kind: 'manual' });
      }
    }
  }
  for (const file of await listFiles(path.join(KNOWLEDGE_DIR, 'books'))) {
    docs.push({ file, source: `book-${slug(path.basename(file))}`, kind: 'book' });
  }

  for (const doc of docs) {
    const meta = sourcesMeta[doc.source] ?? {
      title: path.basename(doc.file).replace(/\.[^.]+$/, ''),
      short: path.basename(doc.file).replace(/\.[^.]+$/, ''),
      license: doc.kind === 'book' ? 'Personal copy, private use only' : 'Unknown, check before sharing',
    };
    process.stdout.write(`Reading ${path.basename(doc.file)}... `);
    let pages;
    try {
      pages = await extractPages(doc.file);
    } catch (err) {
      console.log(`failed: ${err.message}`);
      continue;
    }
    const chunks = chunkPages(pages).filter((c) => isUsefulPassage(c.text));
    chunks.forEach((c, i) => {
      items.push({
        id: `${doc.source}:${i}`,
        kind: 'passage',
        source: doc.source,
        title: meta.short ?? meta.title,
        page: c.page,
        text: c.text,
        embedText: c.text,
      });
    });
    sources.push({ id: doc.source, kind: doc.kind, file: path.relative(KNOWLEDGE_DIR, doc.file), ...meta, passages: chunks.length });
    console.log(`${pages.length} pages, ${chunks.length} passages`);
  }

  // Embed, reusing vectors from the previous index where the text hasn't changed.
  const cache = new Map();
  if (existsSync(INDEX_FILE)) {
    const old = JSON.parse(await readFile(INDEX_FILE, 'utf8'));
    if (old.embeddingModel === config.embeddingModel) for (const it of old.items) cache.set(it.hash, it.vec);
  }
  const todo = [];
  for (const it of items) {
    it.hash = hash(`${config.embeddingModel}\n${it.title}\n${it.embedText}`);
    if (cache.has(it.hash)) it.vec = cache.get(it.hash);
    else todo.push(it);
  }
  console.log(`Embedding ${todo.length} new items (${items.length - todo.length} reused)...`);
  const started = Date.now();
  for (let i = 0; i < todo.length; i += 16) {
    const batch = todo.slice(i, i + 16);
    const vecs = await embed(batch.map((it) => asDocument(it.embedText, it.kind === 'card' ? it.title : 'none')));
    batch.forEach((it, j) => (it.vec = toBase64(vecs[j])));
    process.stdout.write(`\r  ${Math.min(i + 16, todo.length)}/${todo.length}`);
  }
  if (todo.length) console.log(`  (${((Date.now() - started) / 1000).toFixed(0)} s)`);

  const dims = items.length ? fromBase64(items[0].vec).length : 0;
  await mkdir(path.dirname(INDEX_FILE), { recursive: true });
  await writeFile(
    INDEX_FILE,
    JSON.stringify({
      embeddingModel: config.embeddingModel,
      dims,
      builtAt: new Date().toISOString(),
      sources,
      items: items.map(({ embedText, ...rest }) => rest),
    }),
  );
  const cards = items.filter((i) => i.kind === 'card').length;
  console.log(`\nIndex written: ${cards} cards, ${items.length - cards} passages from ${sources.length} documents.`);
  console.log('Restart the app to use it.');
}

main().catch((err) => {
  console.error(err.message);
  process.exit(1);
});

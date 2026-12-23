// Turns PDFs, EPUBs and text files into clean pages of text.
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import AdmZip from 'adm-zip';
import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs';

/** Returns [{ page, text }]. Pages are real pages for PDFs and chapters for EPUBs. */
export async function extractPages(file) {
  const ext = path.extname(file).toLowerCase();
  if (ext === '.pdf') return extractPdf(file);
  if (ext === '.epub') return extractEpub(file);
  if (ext === '.txt' || ext === '.md') return [{ page: 1, text: await readFile(file, 'utf8') }];
  return null;
}

async function extractPdf(file) {
  const data = new Uint8Array(await readFile(file));
  const task = getDocument({ data, isEvalSupported: false, disableFontFace: true, verbosity: 0 });
  const doc = await task.promise;
  const pages = [];
  for (let n = 1; n <= doc.numPages; n++) {
    const page = await doc.getPage(n);
    const content = await page.getTextContent();
    let text = '';
    for (const item of content.items) {
      text += item.str;
      text += item.hasEOL ? '\n' : item.str.endsWith(' ') ? '' : ' ';
    }
    pages.push({ page: n, text });
    page.cleanup();
  }
  await task.destroy();
  return removeRepeatedLines(pages);
}

function htmlToText(html) {
  return html
    .replace(/<(script|style)[\s\S]*?<\/\1>/gi, '')
    .replace(/<\/(p|div|h\d|li|br|tr)>/gi, '\n')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&rsquo;|&lsquo;/g, "'")
    .replace(/&ldquo;|&rdquo;/g, '"')
    .replace(/&mdash;/g, '—')
    .replace(/&#(\d+);/g, (_, d) => String.fromCodePoint(Number(d)));
}

async function extractEpub(file) {
  const zip = new AdmZip(file);
  const read = (p) => zip.readAsText(p.replace(/\\/g, '/'));
  const container = read('META-INF/container.xml');
  const opfPath = container.match(/full-path="([^"]+)"/)?.[1];
  if (!opfPath) return [];
  const opf = read(opfPath);
  const base = path.posix.dirname(opfPath);
  const manifest = {};
  for (const m of opf.matchAll(/<item\b[^>]*>/g)) {
    const id = m[0].match(/\bid="([^"]+)"/)?.[1];
    const href = m[0].match(/\bhref="([^"]+)"/)?.[1];
    if (id && href) manifest[id] = path.posix.join(base === '.' ? '' : base, decodeURIComponent(href));
  }
  const spine = [...opf.matchAll(/<itemref\b[^>]*idref="([^"]+)"/g)].map((m) => manifest[m[1]]).filter(Boolean);
  return spine.map((href, i) => ({ page: i + 1, text: htmlToText(read(href) || '') }));
}

/** Drops running headers and footers: lines that repeat on many pages. */
function removeRepeatedLines(pages) {
  if (pages.length < 5) return pages;
  const key = (l) => l.trim().toLowerCase().replace(/\d+/g, '#');
  const counts = new Map();
  for (const p of pages) {
    for (const k of new Set(p.text.split('\n').map(key).filter(Boolean))) counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  const limit = Math.max(3, pages.length * 0.3);
  return pages.map((p) => ({
    page: p.page,
    text: p.text
      .split('\n')
      .filter((l) => (counts.get(key(l)) ?? 0) < limit && !/^\s*\d{1,4}\s*$/.test(l))
      .join('\n'),
  }));
}

/** Splits pages into ~220-word passages that end on sentence boundaries, with a little overlap. */
export function chunkPages(pages, { target = 220, overlap = 40 } = {}) {
  const sentences = [];
  for (const { page, text } of pages) {
    const flat = text
      .replace(/(\w)-\n(\w)/g, '$1$2') // re-join hyphenated words
      .replace(/[ \t]*\n[ \t]*/g, ' ')
      .replace(/\s{2,}/g, ' ')
      .trim();
    for (const s of flat.split(/(?<=[.!?]["”’)]?)\s+(?=[A-Z"“‘(])/)) {
      if (s.trim()) sentences.push({ page, text: s.trim(), words: s.trim().split(/\s+/).length });
    }
  }
  const chunks = [];
  let cur = [];
  let words = 0;
  const flush = () => {
    if (!cur.length) return;
    chunks.push({ page: cur[0].page, text: cur.map((s) => s.text).join(' ') });
    // Carry the last sentences over so ideas that span a boundary aren't cut in half.
    const keep = [];
    let kw = 0;
    for (let i = cur.length - 1; i >= 0 && kw < overlap; i--) {
      keep.unshift(cur[i]);
      kw += cur[i].words;
    }
    cur = kw < words ? keep : [];
    words = cur.reduce((n, s) => n + s.words, 0);
  };
  for (const s of sentences) {
    if (s.words > target * 2) continue; // tables or garbled text
    cur.push(s);
    words += s.words;
    if (words >= target) flush();
  }
  if (words > 60) flush();
  return chunks;
}

/** Rejects tables of contents, reference lists and garbled text. */
export function isUsefulPassage(text) {
  const words = text.split(/\s+/);
  if (words.length < 50) return false;
  const letters = (text.match(/\p{L}/gu) ?? []).length;
  if (letters / text.length < 0.65) return false;
  if ((text.match(/\.{4,}|(\. ){4,}/g) ?? []).length >= 3) return false; // table of contents
  const years = (text.match(/\(?(19|20)\d{2}[a-z]?\)?[.,;]/g) ?? []).length;
  if (years >= 6) return false; // reference list
  if (/\b(doi|et al\.)/i.test(text) && years >= 3) return false;
  // Worksheets, questionnaires and session checklists.
  if ((text.match(/[□☐£■]/g) ?? []).length >= 3) return false;
  if (/not at all several days|PHQ-9|GAD-7/i.test(text)) return false;
  if ((text.match(/\(\d+\s*-\s*\d+\s*mins?\)/gi) ?? []).length >= 2) return false;
  return true;
}

/** Parses a technique card: "---" front matter, then Markdown. */
export function parseCard(raw) {
  const m = raw.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/);
  if (!m) return null;
  const meta = {};
  for (const line of m[1].split(/\r?\n/)) {
    const kv = line.match(/^(\w+):\s*(.*)$/);
    if (kv) meta[kv[1]] = kv[2].trim();
  }
  return { meta, body: m[2].trim() };
}

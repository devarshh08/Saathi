// Text embeddings from a small local model (EmbeddingGemma by default).
// They run on the CPU (num_gpu: 0) so the chat model keeps the GPU to itself.
import { config } from './config.js';

const BASE = process.env.OLLAMA_URL || 'http://127.0.0.1:11434';

// EmbeddingGemma expects these task prefixes.
export const asQuery = (q) => `task: search result | query: ${q}`;
export const asDocument = (text, title) => `title: ${title || 'none'} | text: ${text}`;

function normalise(v) {
  let n = 0;
  for (const x of v) n += x * x;
  n = Math.sqrt(n) || 1;
  return Float32Array.from(v, (x) => x / n);
}

export async function embed(texts) {
  const res = await fetch(`${BASE}/api/embed`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      model: config.embeddingModel,
      input: texts,
      truncate: true,
      keep_alive: '30m',
      options: { num_gpu: 0 },
    }),
  });
  if (!res.ok) throw new Error(`Embedding failed (${res.status}): ${await res.text()}`);
  const { embeddings } = await res.json();
  return embeddings.map(normalise);
}

export function dot(a, b) {
  let s = 0;
  for (let i = 0; i < a.length; i++) s += a[i] * b[i];
  return s;
}

export const toBase64 = (v) => Buffer.from(v.buffer, v.byteOffset, v.byteLength).toString('base64');
export const fromBase64 = (s) => {
  const buf = Buffer.from(s, 'base64');
  return new Float32Array(buf.buffer, buf.byteOffset, buf.byteLength / 4);
};

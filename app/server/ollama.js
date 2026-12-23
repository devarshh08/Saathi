// Thin client for the local Ollama server (http://127.0.0.1:11434).
import { config } from './config.js';

const BASE = process.env.OLLAMA_URL || 'http://127.0.0.1:11434';

function baseOptions(overrides = {}) {
  return {
    num_ctx: config.contextTokens,
    temperature: config.temperature,
    top_p: 0.8,
    top_k: 20,
    ...overrides,
  };
}

function body({ messages, options, format, stream }) {
  // keep_alive keeps the model loaded between replies; reloading it takes ~15 seconds.
  const b = { model: config.model, messages, stream, think: config.think, keep_alive: '30m', options: baseOptions(options) };
  if (format) b.format = format;
  return JSON.stringify(b);
}

/** Removes any reasoning the model leaks into its visible answer. */
export function cleanReply(text) {
  return text
    .replace(/<think>[\s\S]*?<\/think>/g, '')
    .replace(/^<think>[\s\S]*$/, '')
    .trim();
}

/** Streams the reply token by token. */
export async function* streamChat({ messages, options, signal }) {
  const res = await fetch(`${BASE}/api/chat`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: body({ messages, options, stream: true }),
    signal,
  });
  if (!res.ok) throw new Error(`Ollama returned ${res.status}: ${await res.text()}`);

  const decoder = new TextDecoder();
  let buf = '';
  for await (const chunk of res.body) {
    buf += decoder.decode(chunk, { stream: true });
    let nl;
    while ((nl = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!line) continue;
      const obj = JSON.parse(line);
      if (obj.error) throw new Error(obj.error);
      if (obj.message?.content) yield obj.message.content;
      if (obj.done) return;
    }
  }
}

/** Returns the whole reply at once. */
export async function chat({ messages, options, format }) {
  const res = await fetch(`${BASE}/api/chat`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: body({ messages, options, format, stream: false }),
  });
  if (!res.ok) throw new Error(`Ollama returned ${res.status}: ${await res.text()}`);
  const data = await res.json();
  if (data.error) throw new Error(data.error);
  return cleanReply(data.message?.content ?? '');
}

const tag = (name) => (name.includes(':') ? name : `${name}:latest`);

export async function ollamaStatus() {
  try {
    const res = await fetch(`${BASE}/api/tags`, { signal: AbortSignal.timeout(3000) });
    if (!res.ok) return { running: false, modelInstalled: false, embeddingInstalled: false };
    const { models = [] } = await res.json();
    const has = (name) => models.some((m) => m.name === tag(name) || m.model === tag(name));
    return { running: true, modelInstalled: has(config.model), embeddingInstalled: has(config.embeddingModel) };
  } catch {
    return { running: false, modelInstalled: false, embeddingInstalled: false };
  }
}

/**
 * Downloads a model through Ollama, calling onProgress({ status, completed, total }).
 * Needs the internet once; afterwards everything runs offline.
 */
export async function pullModel(name, onProgress, signal) {
  const res = await fetch(`${BASE}/api/pull`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ model: name, stream: true }),
    signal,
  });
  if (!res.ok) throw new Error(`Download failed (${res.status}): ${await res.text()}`);
  const decoder = new TextDecoder();
  let buf = '';
  for await (const chunk of res.body) {
    buf += decoder.decode(chunk, { stream: true });
    let nl;
    while ((nl = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (!line) continue;
      const ev = JSON.parse(line);
      if (ev.error) throw new Error(ev.error);
      onProgress(ev);
    }
  }
}

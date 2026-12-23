// Conversation logic: builds what the model sees, streams replies, and writes
// notes, homework and the profile when a session ends.
import { config } from './config.js';
import * as cf from './casefile.js';
import * as K from './knowledge.js';
import { chat, cleanReply, streamChat } from './ollama.js';
import * as P from './prompts.js';
import { assess } from './safety.js';

const live = new Map(); // session id -> { id, moodStart, messages, busy }

/** Forget in-memory sessions (after switching to another data folder). */
export const resetLive = () => live.clear();

/** True while a reply or session notes are being written. */
export const anyBusy = () => [...live.values()].some((s) => s.busy);

const httpError = (status, message) => Object.assign(new Error(message), { status });

export async function getLive(id) {
  if (live.has(id)) return live.get(id);
  if (!cf.sessionExists(id)) throw httpError(404, 'Unknown session.');
  const s = await cf.readSession(id);
  if (s.hasNotes) throw httpError(409, 'This session has already ended.');
  const st = {
    id,
    moodStart: s.moodStart,
    messages: s.entries.filter((e) => e.role !== 'safety').map((e) => ({ role: e.role, content: e.text })),
    busy: false,
  };
  live.set(id, st);
  return st;
}

/** Sessions that were never used (no message from the person) are removed. */
async function removeAbandoned() {
  for (const id of await cf.listSessionIds()) {
    if (live.get(id)?.busy) continue;
    const s = await cf.readSession(id);
    if (!s.hasNotes && !s.entries.some((e) => e.role === 'user')) {
      await cf.deleteSession(id);
      live.delete(id);
    }
  }
}

export async function startSession(moodStart) {
  await removeAbandoned();
  const id = await cf.createSession(moodStart);
  live.set(id, { id, moodStart, messages: [], busy: false });
  return id;
}

/** The latest session that has messages but no notes yet. */
export async function openSession() {
  for (const id of await cf.listSessionIds()) {
    const s = await cf.readSession(id);
    if (s.hasNotes) return null;
    if (s.entries.some((e) => e.role === 'user')) return { id, date: s.date };
  }
  return null;
}

async function buildContext(st) {
  const [profile, last, homework] = await Promise.all([
    cf.readProfile(),
    cf.latestNotes(st.id),
    cf.readHomework(),
  ]);
  return {
    firstSession: !last,
    text: P.contextBlock({
      profile,
      lastNotes: last && { label: cf.fmtDate(cf.dateFromId(last.id)), notes: last.notes },
      homework,
      today: cf.fmtDate(new Date()),
      moodStart: st.moodStart,
    }),
  };
}

const estimateTokens = (s) => Math.ceil(s.length / 3.5);

/** System prompt plus as much recent conversation as fits in the context window. */
function fitMessages(system, convo) {
  const budget = config.contextTokens - 1200 - estimateTokens(system);
  const kept = [];
  let used = 0;
  for (let i = convo.length - 1; i >= 0; i--) {
    const cost = estimateTokens(convo[i].content) + 8;
    if (used + cost > budget && kept.length >= 2) break;
    kept.unshift(convo[i]);
    used += cost;
  }
  // Chat templates expect a user turn before the first assistant turn.
  if (kept[0]?.role === 'assistant') kept.unshift({ role: 'user', content: '[The session has started.]' });
  return [{ role: 'system', content: system }, ...kept];
}

/** True if the reply mostly repeats one of the companion's earlier replies. */
function isRepeat(reply, messages) {
  const words = (t) => new Set(t.toLowerCase().match(/[\p{L}']+/gu) ?? []);
  const a = words(reply);
  return messages
    .filter((m) => m.role === 'assistant')
    .some((m) => {
      const b = words(m.content);
      const shared = [...a].filter((w) => b.has(w)).length;
      return shared / Math.max(1, Math.min(a.size, b.size)) > 0.85 && Math.abs(a.size - b.size) < 8;
    });
}

/**
 * Streams one companion reply as NDJSON events:
 *   {type:"safety", level, resources}  {type:"token", text}  {type:"done"}  {type:"error", message}
 */
async function streamReply(st, res, modelConvo) {
  const controller = new AbortController();
  res.on('close', () => {
    if (!res.writableEnded) controller.abort();
  });
  let full = '';
  try {
    for await (const piece of streamChat({ messages: modelConvo, signal: controller.signal })) {
      full += piece;
      res.write(JSON.stringify({ type: 'token', text: piece }) + '\n');
    }
  } catch (err) {
    if (!controller.signal.aborted) res.write(JSON.stringify({ type: 'error', message: err.message }) + '\n');
  }
  let reply = cleanReply(full);

  // Small models occasionally repeat an earlier reply word for word. If so, ask again.
  if (reply && !controller.signal.aborted && isRepeat(reply, st.messages)) {
    try {
      const last = modelConvo.at(-1);
      const retry = cleanReply(
        await chat({
          messages: [
            ...modelConvo.slice(0, -1),
            { ...last, content: `${last.content}\n\n[Your draft reply repeated something you already said. Respond freshly to this latest message, without repeating earlier replies.]` },
          ],
          options: { temperature: 0.9 },
        }),
      );
      if (retry && !isRepeat(retry, st.messages)) {
        reply = retry;
        res.write(JSON.stringify({ type: 'replace', text: reply }) + '\n');
      }
    } catch (err) {
      console.warn('Retry after a repeated reply failed:', err.message);
    }
  }

  if (reply) {
    await cf.appendEntry(st.id, 'assistant', reply);
    st.messages.push({ role: 'assistant', content: reply });
  }
  if (!res.writableEnded) {
    res.write(JSON.stringify({ type: 'done', text: reply }) + '\n');
    res.end();
  }
}

function startStream(res) {
  res.setHeader('content-type', 'application/x-ndjson; charset=utf-8');
  res.setHeader('cache-control', 'no-cache');
  res.flushHeaders?.();
}

async function withLock(st, fn) {
  if (st.busy) throw httpError(409, 'Still working on the last reply.');
  st.busy = true;
  try {
    return await fn();
  } finally {
    st.busy = false;
  }
}

export async function opening(id, res) {
  const st = await getLive(id);
  if (st.messages.length) throw httpError(409, 'This session has already started.');
  await withLock(st, async () => {
    const ctx = await buildContext(st);
    const convo = [{ role: 'user', content: P.openingInstruction({ firstSession: ctx.firstSession, moodStart: st.moodStart }) }];
    startStream(res);
    await streamReply(st, res, [{ role: 'system', content: P.systemPrompt(ctx.text) }, ...convo]);
  });
}

export async function reply(id, text, res) {
  const st = await getLive(id);
  await withLock(st, async () => {
    const history = st.messages.slice();
    const earlier = history.filter((m) => m.role === 'user').map((m) => m.content);
    await cf.appendEntry(id, 'user', text);
    st.messages.push({ role: 'user', content: text });
    startStream(res);

    const { risk, abuse, eating } = await assess(text, earlier);
    if (risk === 'high') {
      res.write(JSON.stringify({ type: 'safety', level: 'high', resources: config.crisisResources }) + '\n');
      await cf.appendEntry(id, 'safety', 'Possible risk of self-harm. Helpline numbers were shown.');
    }
    if (abuse) {
      res.write(JSON.stringify({ type: 'safety', level: 'abuse', resources: config.abuseResources }) + '\n');
      await cf.appendEntry(id, 'safety', 'Possible violence or abuse by someone else. Helpline numbers were shown.');
    }
    const notes = [
      risk === 'high' ? P.CRISIS_NOTE : risk === 'concern' ? P.CONCERN_NOTE : null,
      abuse ? P.ABUSE_NOTE : null,
      eating ? P.EATING_NOTE : null,
    ];

    // In a crisis the model should focus on safety, not techniques.
    const reference = risk === 'high' || abuse ? null : await findReference(text, history, res);

    const ctx = await buildContext(st);
    const convo = st.messages.slice();
    const extras = [...notes, reference].filter(Boolean);
    if (extras.length) convo[convo.length - 1] = { role: 'user', content: `${text}\n\n${extras.join('\n\n')}` };
    await streamReply(st, res, fitMessages(P.systemPrompt(ctx.text), convo));
  });
}

/** Looks up techniques and manual passages for this turn. Never blocks the reply on failure. */
async function findReference(text, history, res) {
  const words = text.split(/\s+/).length;
  if (words < 4) return null; // "ok", "thanks", "yes"
  // A short reply ("yes, let's try that") answers whatever the companion just offered,
  // so search with that. A medium one continues the person's previous message.
  const lastReply = history.findLast((m) => m.role === 'assistant')?.content;
  const prevUser = history.findLast((m) => m.role === 'user')?.content;
  let query = text;
  if (words < 12 && lastReply) query = `${lastReply}\n${text}`;
  else if (words < 25 && prevUser) query = `${prevUser}\n${text}`;
  try {
    const hits = await K.retrieve(query);
    const sources = K.sourcesFor(hits);
    if (sources.length) res.write(JSON.stringify({ type: 'sources', items: sources }) + '\n');
    return K.referenceNote(hits);
  } catch (err) {
    console.warn('Knowledge search failed:', err.message);
    return null;
  }
}

function transcriptText(session, maxChars) {
  const name = {
    user: 'PERSON',
    assistant: `${config.companionName.toUpperCase()} (you)`,
    safety: 'SAFETY SYSTEM',
  };
  let t = session.entries.map((e) => `${name[e.role]}: ${e.text}`).join('\n\n');
  if (t.length > maxChars) t = '[Earlier part of the session omitted]\n\n' + t.slice(-maxChars);
  return t;
}

/** Bullet lines under "Plan until next time", skipping "Nothing agreed." */
function planItems(notes) {
  const section = cf.extractSection(notes, 'Plan until next time') ?? '';
  return section
    .split(/\r?\n/)
    .map((l) => l.match(/^\s*[-*]\s+(?:\[[ xX]\]\s+)?(.+)$/)?.[1]?.trim().replace(/[.;]+$/, ''))
    .filter((t) => t && !/^(nothing|none|no\b)/i.test(t))
    // "Arjun agreed to try writing..." -> "Try writing..."
    .map((t) => t.replace(/^[\p{L} ]{1,30}?\b(?:agreed|decided|wants|plans) to\s+/iu, ''))
    .map((t) => t.charAt(0).toUpperCase() + t.slice(1))
    .slice(0, 5);
}

function stripFences(t) {
  return t.replace(/^```(?:markdown|md)?\s*\n?/i, '').replace(/\n?```\s*$/, '').trim();
}

function looksLikeProfile(md, oldMd) {
  const found = cf.PROFILE_HEADINGS.filter((h) => new RegExp(`^##\\s+${h.replace(/'/g, "['’]")}`, 'mi').test(md));
  return md.startsWith('# Profile') && found.length >= cf.PROFILE_HEADINGS.length - 1 && md.length >= Math.min(200, oldMd.length * 0.5);
}

export async function endSession(id, moodEnd) {
  const st = await getLive(id);
  return withLock(st, async () => {
    // A retry after a failed attempt must not record the end mood twice.
    if (moodEnd && (await cf.readSession(id)).moodEnd == null) await cf.appendMoodEnd(id, moodEnd);
    const session = await cf.readSession(id);
    if (!session.entries.some((e) => e.role === 'user')) {
      await cf.deleteSession(id);
      live.delete(id);
      return { notes: null, discarded: true };
    }

    const when = cf.dateFromId(id);
    const transcript = transcriptText(session, Math.floor((config.contextTokens - 1500) * 3));
    let body = stripFences(
      await chat({
        messages: [
          { role: 'system', content: P.notesPrompt() },
          { role: 'user', content: `Transcript of the session on ${cf.fmtDate(when)}:\n\n${transcript}` },
        ],
        options: { temperature: 0.3, num_predict: 1200 },
      }),
    );
    // The small model sometimes stops before the last section; keep the structure complete.
    for (const h of P.NOTE_SECTIONS) {
      if (!new RegExp(`^##\\s+${h}`, 'mi').test(body)) body += `\n\n## ${h}\nNot recorded.`;
    }
    const mood =
      session.moodStart || session.moodEnd
        ? `Mood: ${session.moodStart ?? '?'}/10 at the start, ${session.moodEnd ?? '?'}/10 at the end.\n\n`
        : '';
    const notes = `# Session notes: ${cf.fmtDate(when)}, ${cf.fmtTime(when)}\n\n${mood}${body.replace(/^#\s.*\n+/, '')}`;
    await cf.writeNotes(id, notes);

    await cf.addHomework(planItems(notes), cf.fmtDate(when));
    await cf.appendMood(id, session.moodStart, session.moodEnd);

    let profileUpdated = false;
    try {
      const oldProfile = await cf.readProfile();
      const updated = stripFences(
        await chat({
          messages: [
            { role: 'system', content: P.profilePrompt() },
            { role: 'user', content: `Current profile:\n\n${oldProfile}\n\nNotes from the latest session:\n\n${notes}` },
          ],
          options: { temperature: 0.2, num_predict: 900 },
        }),
      );
      if (looksLikeProfile(updated, oldProfile)) {
        await cf.writeProfile(updated);
        profileUpdated = true;
      }
    } catch (err) {
      console.error('Profile update failed:', err.message);
    }

    live.delete(id);
    return { notes, profileUpdated };
  });
}

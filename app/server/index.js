import { exec } from 'node:child_process';
import { existsSync } from 'node:fs';
import path from 'node:path';
import express from 'express';
import { config, DATA_DIR, DIST_DIR } from './config.js';
import * as cf from './casefile.js';
import * as DF from './datafolder.js';
import { ollamaStatus, pullModel } from './ollama.js';
import * as K from './knowledge.js';
import * as S from './sessions.js';

// Development uses the project's therapist-data/ folder. The desktop app uses the folder you
// chose (saved per device); with none yet, the interface shows the setup screen first.
const startDir = DF.startupFolder(DATA_DIR);
if (startDir) DF.useFolder(startDir);

const kb = K.loadIndex();
console.log(kb ? `Knowledge base: ${K.indexInfo().cards} cards, ${K.indexInfo().passages} passages.` : 'No knowledge base yet. Run `npm run kb` to build one.');

const app = express();
app.use(express.json({ limit: '256kb' }));

const mood = (v) => (Number.isInteger(v) && v >= 1 && v <= 10 ? v : null);
let dataReady = Boolean(startDir);

app.get('/api/status', async (_req, res) => {
  res.json({
    ...(await ollamaStatus()),
    model: config.model,
    customModel: Boolean(config.customModel),
    embeddingModel: config.embeddingModel,
    companionName: config.companionName,
    crisisResources: config.crisisResources,
    desktop: DF.DESKTOP,
    needsSetup: !dataReady,
    dataDir: dataReady ? cf.getDataDir() : null,
  });
});

// ---------- data folder setup ----------

app.get('/api/setup', (_req, res) => {
  res.json({
    desktop: DF.DESKTOP,
    device: DF.deviceName(),
    dataDir: dataReady ? cf.getDataDir() : null,
    current: dataReady ? DF.inspectFolder(cf.getDataDir()) : null,
  });
});

app.post('/api/setup/pick', async (req, res) => {
  const title = req.body?.purpose === 'existing' ? 'Choose your existing Saathi data folder' : 'Choose where to keep your Saathi data';
  const dir = await DF.pickFolder(title);
  res.json({ dir, info: dir ? DF.inspectFolder(dir) : null });
});

app.post('/api/setup/inspect', (req, res) => {
  const dir = typeof req.body?.dir === 'string' ? req.body.dir.trim() : '';
  if (!dir) return res.status(400).json({ error: 'Enter a folder path.' });
  res.json({ info: DF.inspectFolder(dir) });
});

app.post('/api/setup/use', (req, res) => {
  if (S.anyBusy()) return res.status(409).json({ error: 'Wait for the current reply or notes to finish first.' });
  const raw = typeof req.body?.dir === 'string' ? req.body.dir.trim() : '';
  if (!raw) return res.status(400).json({ error: 'Choose a folder first.' });
  const mode = req.body?.mode === 'existing' ? 'existing' : 'new';
  let dir = path.resolve(raw);
  const info = DF.inspectFolder(dir);

  if (info.isFile) return res.status(400).json({ error: 'That is a file, not a folder.' });
  if (info.exists && !info.writable) return res.status(400).json({ error: "Saathi can't write to that folder. Choose another one." });
  if (info.newerFormat) return res.status(400).json({ error: 'This folder was made by a newer version of Saathi. Update the app first.' });

  if (mode === 'existing') {
    if (!info.isSaathi) return res.status(400).json({ error: "That folder doesn't contain Saathi data. Choose the folder that has profile.md and a sessions folder in it." });
    if (info.inUseElsewhere && !req.body?.force) {
      return res.status(409).json({
        error: `This folder was in use on ${info.lastOpenedBy.device} a few minutes ago. If Saathi is still open there, close it first so the two don't overwrite each other.`,
        inUseElsewhere: true,
      });
    }
  } else if (info.exists && !info.empty && !info.isSaathi) {
    // Don't scatter files into a folder that already holds other things.
    dir = path.join(dir, 'Saathi data');
  }

  DF.useFolder(dir);
  S.resetLive();
  if (DF.DESKTOP) DF.writeSettings({ dataDir: dir });
  dataReady = true;
  res.json({ dataDir: dir, info: DF.inspectFolder(dir) });
});

// Everything below needs a data folder.
app.use(['/api/casefile', '/api/sessions', '/api/homework'], (_req, res, next) => {
  if (!dataReady) return res.status(409).json({ error: 'Choose where to keep your data first.', needsSetup: true });
  next();
});

// ---------- first-run model download ----------

app.post('/api/models/download', async (_req, res) => {
  res.setHeader('content-type', 'application/x-ndjson; charset=utf-8');
  const send = (o) => res.write(JSON.stringify(o) + '\n');
  const controller = new AbortController();
  res.on('close', () => !res.writableEnded && controller.abort());
  try {
    const status = await ollamaStatus();
    if (!status.running) throw new Error("The model runtime isn't running. Restart Saathi.");
    // Saathi's own fine-tuned model isn't in Ollama's library: it ships inside the package.
    if (!status.modelInstalled && config.customModel) {
      throw new Error("Saathi's language model is missing from this copy (it lives in the package's models folder). Get a fresh copy of the package.");
    }
    const needed = [
      !status.modelInstalled && config.model,
      !status.embeddingInstalled && config.embeddingModel,
    ].filter(Boolean);
    for (const model of needed) {
      await pullModel(model, (ev) => send({ type: 'progress', model, status: ev.status, completed: ev.completed ?? 0, total: ev.total ?? 0 }), controller.signal);
    }
    send({ type: 'done' });
  } catch (err) {
    if (!controller.signal.aborted) send({ type: 'error', message: err.message });
  }
  res.end();
});

// ---------- case file and sessions ----------

app.get('/api/casefile', async (_req, res) => {
  const [profile, homework, sessions, open] = await Promise.all([
    cf.readProfile(),
    cf.readHomework(),
    cf.listSessions(),
    S.openSession(),
  ]);
  res.json({ profile, homework, sessions, openSession: open });
});

app.get('/api/sessions/:id', async (req, res) => {
  const { id } = req.params;
  if (!cf.sessionExists(id)) return res.status(404).json({ error: 'Unknown session.' });
  res.json({ ...(await cf.readSession(id)), notes: await cf.readNotes(id) });
});

app.post('/api/sessions', async (req, res) => {
  const id = await S.startSession(mood(req.body?.mood));
  res.json({ id });
});

app.post('/api/sessions/:id/opening', async (req, res) => {
  await S.opening(req.params.id, res);
});

app.post('/api/sessions/:id/messages', async (req, res) => {
  const text = typeof req.body?.text === 'string' ? req.body.text.trim() : '';
  if (!text) return res.status(400).json({ error: 'Write something first.' });
  if (text.length > 8000) return res.status(400).json({ error: 'That message is too long. Try splitting it up.' });
  await S.reply(req.params.id, text, res);
});

app.post('/api/sessions/:id/end', async (req, res) => {
  res.json(await S.endSession(req.params.id, mood(req.body?.mood)));
});

app.get('/api/library', (_req, res) => {
  const info = K.indexInfo();
  res.json({
    cards: K.listCards(),
    sources: info?.sources.map(({ id, title, license, passages, kind }) => ({ id, title, license, passages, kind })) ?? [],
  });
});

app.patch('/api/homework', async (req, res) => {
  await cf.setHomeworkDone(req.body?.line, Boolean(req.body?.done));
  res.json({ homework: await cf.readHomework() });
});

// ---------- desktop app: stop when the window has closed ----------

let lastBeat = 0;
app.post('/api/heartbeat', (_req, res) => {
  lastBeat = Date.now();
  res.json({ ok: true });
});
if (DF.DESKTOP) {
  setInterval(() => {
    if (lastBeat && Date.now() - lastBeat > 45_000 && !S.anyBusy()) {
      console.log('Window closed; stopping.');
      process.exit(0);
    }
  }, 5_000).unref();
}

if (existsSync(DIST_DIR)) {
  app.use(express.static(DIST_DIR));
  app.get(/^(?!\/api\/).*/, (_req, res) => res.sendFile(path.join(DIST_DIR, 'index.html')));
}

app.use((err, _req, res, _next) => {
  const status = err.status ?? 500;
  if (status >= 500) console.error(err);
  const message = status >= 500 ? `Something went wrong: ${err.message}` : err.message;
  if (res.headersSent) {
    // Mid-stream: report it as a stream event.
    res.end(JSON.stringify({ type: 'error', message }) + '\n');
  } else {
    res.status(status).json({ error: message });
  }
});

// PORT lets the evaluation and the desktop app run their own copies without clashing.
const port = Number(process.env.PORT) || config.port;
app.listen(port, '127.0.0.1', () => {
  const url = `http://127.0.0.1:${port}`;
  console.log(`${config.companionName} is running at ${url}`);
  console.log(dataReady ? `Data folder: ${cf.getDataDir()}` : 'No data folder yet: the app will ask for one.');
  if (process.argv.includes('--open')) exec(`start "" "${url}"`);
});

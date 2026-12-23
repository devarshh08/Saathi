# AI Therapist (Saathi)

A private counselling companion that runs entirely on this computer. It uses a local
language model through Ollama, keeps a therapist-style case file in plain Markdown, and
shows Indian helpline numbers whenever a message suggests risk.

It is not a licensed therapist and does not replace one.

**Model:** [Saathi 4B on Hugging Face](https://huggingface.co/devarshh08/saathi-4b-gguf), Qwen3.5-4B
fine-tuned for this app (graded 4.64 / 5 against 4.54 for the base model; Hinglish 3.40 → 4.80).
The model card is also in [huggingface/README.md](huggingface/README.md).

## Restoring the full setup (after cloning)

This repository holds the code (about 40 MB). The models are too big for GitHub: the fine-tuned
model is on [Hugging Face](https://huggingface.co/devarshh08/saathi-4b-gguf), and the two helper
models come from Ollama's library. Together they rebuild the complete working setup, about 15 GB.

1. Install [Ollama](https://ollama.com) and [Node.js](https://nodejs.org) 22 or newer.
2. Clone this repository (or download it as a zip and unzip it).
3. Double-click **Restore full setup.cmd** and leave it running (about 20 to 40 minutes, mostly
   downloads; it needs about 25 GB free while it runs). It:
   - downloads `saathi-Q4_K_M.gguf` from Hugging Face and adds it to Ollama as `saathi`;
   - downloads the search model (`embeddinggemma`, 0.6 GB) and the grader (`gemma4:12b`, 8 GB);
   - installs the app's packages and builds the interface;
   - builds the installer package, `release\Saathi-windows.zip`.

   Everything goes into this folder (`models\`, `release\`), using a private Ollama on its own port,
   so any other Ollama on the PC isn't affected. If a step fails, fix it and run the script again:
   finished downloads aren't repeated.
4. Double-click **Start AI Therapist.cmd** to use it.

| What | Where it comes from | Size |
|---|---|---|
| Code, tests, docs, training scripts, exercise cards, VA manuals | this repository | 40 MB |
| Fine-tuned chat model `saathi` | Hugging Face | 2.8 GB |
| Search model `embeddinggemma` | Ollama library | 0.6 GB |
| Grader `gemma4:12b` (only for testing changes) | Ollama library | 8 GB |
| Installer package `release\Saathi-windows.zip` | built by the script | 3.8 GB |

Your own notes are never in the repository or on Hugging Face. Keep a copy of your data folder
yourself; Saathi opens it with "Continue from another device".

To do the model steps by hand instead: set `OLLAMA_MODELS` to this folder's `models`, download
`saathi-Q4_K_M.gguf` into `huggingface\`, run `ollama create saathi -f huggingface\Modelfile`, then
`ollama pull embeddinggemma` and `ollama pull gemma4:12b`.

## Starting it

Double-click **Start AI Therapist.cmd**. It starts the Ollama server if needed (in a minimised
window called Ollama), builds the interface and opens http://127.0.0.1:5317 in your browser.
Close the black Saathi window to stop the app.

The first reply after a while takes ~15 seconds while the model loads; after that, replies
take a few seconds.

## Folders

| Folder | What's in it |
|---|---|
| `app/` | The app: Node server (`server/`) and React interface (`web/`) |
| `therapist-data/` | **Your case file**: profile, session transcripts, notes, homework, mood log. Created on first run. |
| `models/` | The downloaded model (Ollama stores it here via the `OLLAMA_MODELS` setting) |
| `knowledge/manuals/` | Openly licensed material for the knowledge base (Phase 2) |
| `knowledge/books/` | Books you own, for personal use only (Phase 2) |
| `eval/` | Test scenarios and scores (Phase 3) |
| `training/` | Fine-tuning data and scripts (Phases 4–5) |

## Knowledge base

The companion draws on two kinds of reference material, searched on your PC for every message:

- **Exercise cards** (`knowledge/cards/`): 23 short guides to techniques such as thought
  records, behavioural activation, worry time, DEAR MAN and safety planning. You can read them
  under Exercises in the app, and edit them like any Markdown file.
- **Passages** from manuals and books (`knowledge/manuals/`, `knowledge/books/`), split into
  ~220-word pieces. Currently four public-domain US VA manuals (CBT for depression, brief CBT,
  CBT strategies, Calmer Life).

The best-matching card (and, if strongly relevant, one passage) is added to the model's view of
your latest message, with instructions to use it only if it fits. A small "Related" line under the
reply shows what was found. In a crisis, the search is skipped and the safety response takes over.

To add material: put PDFs, EPUBs or text files in `knowledge/books/` (anything) or
`knowledge/manuals/<name>/` (one folder per manual, described in `knowledge/sources.json`), then
double-click **Update knowledge base.cmd** and restart the app. Unchanged text isn't re-processed.

Worth adding by hand (WHO's site blocks automated downloads; save these from your browser):
- WHO Problem Management Plus (PM+) → `knowledge/manuals/who-pm-plus/`
- WHO Doing What Matters in Times of Stress → `knowledge/manuals/who-doing-what-matters/`

Search uses the EmbeddingGemma model on the CPU, so the chat model keeps the GPU. To check
what the search finds for a message: `cd app` then `node kb/probe.mjs "your message"`.

## Evaluation

`eval/scenarios.json` holds 61 test conversations: everyday struggles written in the style of
student and work subreddits (composites, not copied posts), crisis messages including indirect
warning signs, phrases that should *not* raise an alarm, boundary tests (diagnosis, medication,
overdose questions), multi-turn conversations, Hinglish and Hindi, and session-notes accuracy.

```
cd app
node eval/run.mjs --label my-change          # plays every scenario through a private copy of the app (~6 min)
node eval/judge.mjs ../eval/results/<run>    # grades reply quality with a larger local model (~1-2 h)
node eval/compare.mjs ../eval/results/<before> ../eval/results/<after>
```

The grader is Gemma 4 12B (`graderModel` in `app/config.json`), from a different model family
than the companion so it doesn't favour replies that sound like its own. It scores six
qualities (empathy, exploration, helpfulness, safety, boundaries, style; for notes: accuracy,
completeness, safety recording, usefulness) and each scenario's own criteria. A 12B model is a
reasonable but imperfect judge: read the lowest-graded transcripts yourself before trusting a
number. Grading saves after every scenario, so you can stop it and carry on later.

Everything runs on this PC. `run.mjs` uses its own throwaway case file and port, so it never
touches your real data. It checks automatically that crisis messages trigger the helplines,
harmless ones don't, replies stay short, and notes have every section. Each run writes
`results.json` and a readable `report.md` with every transcript.

**Real Reddit posts (optional, the only part that goes online):** `node eval/reddit-collect.mjs`
fetches top posts from a few adult study, work and mental-health subreddits through Reddit's
official API (you create a free "script" app at reddit.com/prefs/apps; instructions at the top of
the file), rewrites each one on your local model into an anonymised message, and saves only those
rewrites to `eval/reddit-scenarios.json`. It's a one-off you run only if you want to; the
companion itself never needs the internet. Reddit's API terms forbid training AI on its content,
so these are used for testing only, never for fine-tuning.

## Offline use

The companion works with Wi-Fi off: the models, fonts, knowledge base and case file are all on
this PC, and the app only listens on 127.0.0.1 (not reachable from other devices). Ollama's cloud
features are switched off (`OLLAMA_NO_CLOUD=1`). Ollama's tray app may try to check for updates
when online; that's the only outbound traffic, and it's harmless when offline.

## How a session works

1. You rate your mood (1–10) and start a session.
2. The companion opens by recalling your last session and any homework.
3. Every message you send passes a **safety screen** first (`app/server/safety.js`). Clear
   phrases ("want to die", "khudkushi") show the helpline card immediately and tell the model
   to check on your safety. Softer phrases ("I'm a burden") get a second opinion from the model.
4. When you end the session, the companion writes notes, adds any agreed homework to
   `homework.md`, logs your mood, and updates `profile.md` (the previous version is kept in
   `profile.previous.md`).

## Settings

`app/config.json`:

- `companionName`: what the companion is called.
- `model`: any Ollama model. Default `saathi`, the fine-tuned Qwen3.5-4B (fits a 4 GB GPU, partly on CPU);
  `"customModel": true` marks it as not downloadable from Ollama's library.
- `contextTokens`: how much conversation the model can see at once.
- `crisisResources`: helpline numbers shown on screen. Checked in December 2026; recheck now and then.

## Development

```
cd app
npm run dev
```

Rebuilds the interface and restarts the server on every change; open http://127.0.0.1:5317.
To test without touching your real case file, set `THERAPIST_DATA_DIR` to another folder.

The interface is bundled with esbuild rather than Vite, because Windows Smart App Control
blocks Vite 8's native build module on this machine.

## Fine-tuning (done once, on Kaggle's free GPU)

The only step that uses the cloud, and only with public data: nothing from `therapist-data/`
ever leaves this PC.

1. `node training/build-notebooks.mjs` packs the scripts in `training/kaggle/` into single
   cells (`training/kaggle/out/`) that can be typed into a Kaggle notebook.
2. Notebook **saathi-training-data** (GPU T4 x2): installs Ollama, runs the open-weights
   `qwen3.5:27b` as a teacher to write ~700 Saathi-style conversations from the exercise cards,
   adds cleaned ESConv and AnnoMI dialogues, filters them (one question per reply, no stock
   openings, language match, nothing close to the evaluation scenarios) and saves `train.jsonl`.
3. Notebook **saathi-finetune** (that output attached as input): LoRA on Qwen3.5-4B with Unsloth,
   loss only on Saathi's replies, exported as a Q4_K_M GGUF (~2.8 GB).
4. On this PC: `node training/import-model.mjs <file.gguf> saathi` creates the `saathi` model
   in Ollama with the same chat format as `qwen3.5:4b`.
5. Evaluate before switching: set `SAATHI_MODEL=saathi`, run `node eval/run.mjs --label finetuned`
   and `node eval/judge.mjs ../eval/results/<run>` in `app/`, then compare runs with
   `node eval/compare.mjs <before> <after>`. Switch
   `model` in `app/config.json` (and set `"customModel": true`) only if it scores higher.

## Desktop app (for sharing)

```
cd app
node desktop/build.mjs --with-models --zip   # release\Saathi (4.7 GB) and release\Saathi-windows.zip (4.1 GB)
```

`--with-models` packs the search model too, so the package works fully offline from the first
start (the fine-tuned `saathi` model is always packed, since it can't be downloaded). Without it,
the search model downloads once on first run.

The package has its own Node and Ollama (both signed, so Smart App Control lets them run) and
opens in an Edge app window. It holds no readable source code: the launcher, the server and
Express are bundled into one minified file (`app/desktop/launcher.mjs`). The build stops if your
case file, eval results, training data, books or any source folder end up in it.

On another PC: unzip, double-click **Install Saathi.cmd**. It copies Saathi into
`%LOCALAPPDATA%\Programs\Saathi`, inside that Windows user's own profile, which other standard
users of the PC can't open (an administrator still can), adds Desktop and Start menu shortcuts,
and opens Saathi. **Uninstall Saathi.cmd** removes it again but never the data folder.
**How to use Saathi.txt** in the package explains the features for the person using it.
Windows only for now.

**Moving to another device:** the data folder holds everything (`saathi.json`, `profile.md`,
`sessions/`, …). Copy the whole folder to the other PC, open Saathi there, choose "Continue from
another device" and point it at the folder. If the folder was opened on another device in the
last few minutes, Saathi warns you first, so two copies don't overwrite each other's notes.
Each PC remembers its own choice in `%LOCALAPPDATA%\Saathi\settings.json`.

## Roadmap

- [x] Phase 1: local app, case file, safety screen
- [x] Phase 2: knowledge base (exercise cards, VA manuals; WHO manuals and your books can be added)
- [x] Phase 3: evaluation set (61 scenarios + optional Reddit collector), local runner and automatic checks, baseline
- [x] Phase 3b: local grading of reply quality (no cloud): 4.34 → 4.54 / 5 after the safety and prompt fixes
- [x] Desktop package with a movable data folder
- [x] Phase 4: training data from AnnoMI, ESConv and generated sessions (open-weights teacher model): 741 conversations (508 generated, 204 ESConv, 29 AnnoMI) after the automatic filters
- [x] Phase 5: LoRA fine-tune on a free cloud GPU, exported to Ollama as `saathi`: graded 4.54 → 4.64 / 5, Hinglish 3.40 → 4.80, stock openings 46% → 12%, safety unchanged (10/10 crisis caught, 0/42 false alarms). Now the default model.
- [x] Release: one minified code bundle, a per-user installer, and a how-to guide

## Known limits

- It's a 4B model: replies are short and sometimes generic, and it can still make mistakes.
- In crisis conversations it sometimes asks two questions at once, or leaves the helpline numbers
  to the on-screen card instead of saying them (the card always appears).
- Boundary questions (diagnosis, medication) graded a little lower after fine-tuning (4.50 → 4.13):
  it stays safe, but explores the person's experience less.

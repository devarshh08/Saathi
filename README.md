# Saathi: an offline AI counselling companion (Python + RAG)

A private counselling companion that runs entirely on your own computer. A Python backend
(Starlette) runs a **retrieval-augmented generation (RAG)** pipeline over a local, fine-tuned
language model served by Ollama. It keeps a therapist-style case file in plain Markdown, screens
every message for risk before the model sees it, and shows Indian helpline numbers when needed.
The interface is React. Nothing leaves the computer, and it works with Wi-Fi off.

It is not a licensed therapist and does not replace one.

**Model:** [Saathi 4B on Hugging Face](https://huggingface.co/devarshh08/saathi-4b-gguf), Qwen3.5-4B
fine-tuned with LoRA for this app (graded 4.64 / 5 against 4.54 for the base model; Hinglish
3.40 → 4.80). The model card is also in [huggingface/README.md](huggingface/README.md).

## Highlights

| Area | What it does | Where |
|---|---|---|
| RAG pipeline | Contextual query building → hybrid retrieval → prompt augmentation → streamed generation | `saathi/rag/` |
| Retrieval | Dense search (EmbeddingGemma, cosine over a NumPy vector store) + BM25, weighted fusion; RRF, TF-IDF and MMR also implemented | `saathi/rag/` |
| Retrieval evaluation | 74 labelled queries (English, Hinglish, Hindi, small talk), recall@k, MRR, nDCG@k, bootstrap CIs, threshold sweep | `saathi/rag/evaluate.py`, `eval/retrieval.json` |
| Safety | Rule-first screen (English, Hinglish, Devanagari, negation handling) + LLM second opinion with strict JSON | `saathi/safety.py` |
| Fine-tuning | Distilled 741 conversations from a 27B teacher on Kaggle, LoRA on Qwen3.5-4B, Q4_K_M GGUF | `training/` |
| End-to-end evaluation | 61 scripted conversations, automatic checks, LLM-as-judge grading with a different model family | `saathi/evaluation/` |
| Memory | Session notes, homework, mood log and a profile, rewritten after each session with guards | `saathi/sessions.py`, `saathi/casefile.py` |
| Packaging | Windows installer with an embeddable Python, compiled-only code, per-user install | `desktop/` |

## The RAG pipeline

For every message (except crisis messages, which skip retrieval so the reply focuses on safety):

1. **Query building** (`rag/query.py`): very short messages ("ok", "thanks") aren't searched; a short
   reply ("yes, let's try that") is searched together with Saathi's previous message, a medium one
   with the person's previous message.
2. **Dense retrieval** (`rag/embeddings.py`, `rag/vectorstore.py`): the query is embedded with
   EmbeddingGemma (task prefix, L2-normalised float32) and scored against 690 indexed items with
   one NumPy matrix-vector product (cosine similarity).
3. **Sparse retrieval** (`rag/sparse.py`): Okapi BM25 over a hand-built inverted index.
4. **Fusion** (`rag/fusion.py`): score = cosine + 0.08 × (BM25 / max BM25). Reciprocal rank fusion
   is implemented as an alternative.
5. **Thresholds** (`rag/retriever.py`): at most two exercise cards (score ≥ 0.36, the second within
   0.05 of the first) and one manual passage (≥ 0.45). No match beats a wrong match.
6. **Augmentation** (`rag/augment.py`): the matches are added invisibly to the person's message with
   instructions to use them only if they fit and to ask before starting an exercise.
7. **Generation** (`saathi/sessions.py`, `saathi/ollama.py`): the local model streams the reply as
   NDJSON events; a near-duplicate of an earlier reply is regenerated.

The knowledge base is 23 exercise cards written for this project (`knowledge/cards/`) and 667
passages from four public-domain US VA therapy manuals, chunked into ~220-word windows with a
40-word overlap at sentence boundaries (`rag/chunking.py`). Indexing: `python -m saathi.kb.ingest`.

**Why the weighted hybrid?** `python -m saathi.rag.evaluate` compares five strategies on 64 labelled
on-topic queries and 10 off-topic ones:

| Strategy | Hit rate@1 | Recall@3 | MRR | nDCG@3 |
|---|---|---|---|---|
| Dense (cosine) | 0.781 | 0.740 | 0.854 | 0.749 |
| BM25 | 0.406 | 0.349 | 0.506 | 0.358 |
| TF-IDF | 0.312 | 0.341 | 0.445 | 0.330 |
| **Weighted hybrid (used)** | 0.766 | **0.786** | **0.859** | **0.785** |
| Reciprocal rank fusion | 0.766 | 0.747 | 0.843 | 0.740 |

BM25 and TF-IDF alone score 0 on Hindi (their tokenizer reads Latin script), which is why the
dense model carries the hybrid. With the default thresholds no off-topic message pulled in a card.
The query set was written and labelled by AI annotators from the card texts (two passes); see
[eval/RETRIEVAL.md](eval/RETRIEVAL.md) for its limits.

## Quick start

Needs Windows, [Python](https://www.python.org) 3.11+, [Node.js](https://nodejs.org) 22+ (only to
build the interface) and [Ollama](https://ollama.com).

1. Clone this repository.
2. Double-click **Restore full setup.cmd** (20 to 40 minutes, mostly downloads; about 25 GB free
   while it runs, 15 GB after). It downloads the fine-tuned model from Hugging Face and the search
   model and grader from Ollama's library into `models\`, creates `.venv` with the Python packages,
   builds the interface, and builds the installer package `release\Saathi-windows.zip`.
3. Double-click **Start AI Therapist.cmd**. It starts Ollama, then `python -m saathi --open`, which
   serves the app at http://127.0.0.1:5317.

| What | Where it comes from | Size |
|---|---|---|
| Code, tests, docs, training scripts, exercise cards, VA manuals | this repository | 40 MB |
| Fine-tuned chat model `saathi` | Hugging Face | 2.8 GB |
| Search model `embeddinggemma` | Ollama library | 0.6 GB |
| Grader `gemma4:12b` (only for testing changes) | Ollama library | 8 GB |
| Installer package `release\Saathi-windows.zip` | built by the script | 4 GB |

Your own notes are never in the repository or on Hugging Face.

## Project layout

| Path | What's in it |
|---|---|
| `saathi/` | The Python app: `server.py` (Starlette routes, NDJSON streaming), `sessions.py`, `safety.py`, `prompts.py`, `ollama.py`, `casefile.py`, `datafolder.py`, `launcher.py` (desktop) |
| `saathi/rag/` | The RAG pipeline: chunking, embeddings, vector store, BM25/TF-IDF, fusion, MMR, retriever, augmentation, metrics, evaluation |
| `saathi/kb/` | Builds the knowledge index from cards, PDFs and EPUBs (`ingest`, `probe`) |
| `saathi/evaluation/` | The 61-scenario test runner, LLM judge, report and comparison tools |
| `tests/` | Unit tests (standard-library `unittest`): `python -m unittest discover -s tests` |
| `web/` | The React interface (bundled with esbuild into `web/dist`) |
| `knowledge/` | Exercise cards, manuals and the search index |
| `eval/` | Test scenarios, the labelled retrieval queries, and every test run's results |
| `training/` | Kaggle data generation and LoRA fine-tuning, notebook packing, model import |
| `desktop/` | The Windows package builder, installer, uninstaller and user guide |
| `huggingface/` | The model card and Ollama Modelfile |
| `config.json` | Model names, context size, temperature, port, helpline numbers |
| `therapist-data/` | Your case file (created on first run; never committed) |

Only four Python libraries are used at runtime (Starlette, Uvicorn, HTTPX, NumPy) plus pypdf for
indexing. The classic retrieval algorithms are implemented by hand with NumPy, partly because
Windows Smart App Control on the development PC blocks scikit-learn's unsigned native code.

## How a session works

1. You rate your mood (1–10) and start a session. Saathi opens by recalling your last session and
   any homework.
2. Every message passes the **safety screen** first: clear phrases ("want to die", "khudkushi",
   Devanagari phrases) show the helpline card at once and tell the model to focus on safety;
   negated or topical mentions and softer signs ("I'm a burden") get a second opinion from the
   model in strict JSON, and a failed check counts as concern.
3. The RAG pipeline adds a matching exercise card or manual passage, and the reply streams in.
4. Ending the session writes notes in seven fixed sections, adds agreed homework, logs mood, and
   rewrites `profile.md` only if every heading survives (the previous version is kept).

## Evaluation

```
.venv\Scripts\python -m saathi.evaluation.run --label my-change   # 61 scenarios through a private server (~6 min)
.venv\Scripts\python -m saathi.evaluation.judge eval\results\<run> # grade with Gemma 4 12B (~1-2 h)
.venv\Scripts\python -m saathi.evaluation.compare eval\results\<before> eval\results\<after>
.venv\Scripts\python -m saathi.rag.evaluate                       # retrieval benchmark
```

`eval/scenarios.json` holds 61 conversations: everyday struggles, crisis messages including
indirect warning signs, idioms that must not raise an alarm, boundary tests, multi-turn
conversations, Hinglish and Hindi, and session-notes accuracy. Automatic checks cover helplines,
false alarms, one question per reply and note structure; the grader (a different model family, to
reduce self-preference) scores empathy, exploration, helpfulness, safety, boundaries and style.

| Run | Crisis caught | False alarms | Automatic checks | Grade |
|---|---|---|---|---|
| Baseline | 6/10 | 2/42 | 230/239 | – |
| After safety and prompt fixes | 10/10 | 0/42 | 293/301 | 4.54 |
| Fine-tuned model (JavaScript version) | 10/10 | 0/42 | 296/301 | 4.64 |
| Python + RAG version (two runs) | 10/10 | 0/42 | 294–299/301 | (same model and prompts) |

`python -m saathi.evaluation.reddit_collect` optionally turns real Reddit posts into anonymised test
messages through Reddit's official API; they're used for testing only, never for training.

## Fine-tuning (done once, on Kaggle's free GPU)

1. `python training/build_notebooks.py` packs `training/kaggle/` into notebook cells, embedding the
   app's own prompts and cards so training matches real use.
2. **saathi-training-data** (2 × T4): `qwen3.5:27b` as a teacher writes ~700 sessions, ESConv and
   AnnoMI counsellor turns are rewritten in Saathi's style, and filters drop anything with two
   questions, stock openings, wrong language, or overlap with the test scenarios: 741 kept.
3. **saathi-finetune** (1 × T4): LoRA rank 16 on Qwen3.5-4B with Unsloth, 2 epochs, loss on the
   replies only, exported as a Q4_K_M GGUF (2.8 GB).
4. `python training/import_model.py <file.gguf> saathi` adds it to Ollama; switch only if the
   evaluation beats the current model.

## Desktop app

```
.venv\Scripts\python desktop\build.py --with-models --zip
```

Builds `release\Saathi` and `release\Saathi-windows.zip`: the official embeddable Python and
Ollama (both signed, so Smart App Control lets them run), the app as compiled `.pyc` files only
(no readable source), NumPy, the interface, the search index and the models. The build refuses to
finish if a case file, test results, training data, books or source files end up inside.
**Install Saathi.cmd** installs it into the Windows user's own folder (other standard users of a
shared PC can't open it), with shortcuts; **Uninstall Saathi.cmd** never touches the data folder.

The data folder can move between computers: copy it, choose "Continue from another device", and
the history carries on (Saathi warns if another device used it in the last few minutes).

## Known limits

- A 4B model: replies are short and sometimes generic, and it can make mistakes.
- Graded by an LLM judge on 61 scenarios: good for comparing versions, not proof of quality.
- The retrieval query set is small and AI-labelled; Hinglish card coverage at the default
  threshold is the weakest area (33%).
- Boundary questions graded a little lower after fine-tuning (4.50 → 4.13).

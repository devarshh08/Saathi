---
license: apache-2.0
base_model: Qwen/Qwen3.5-4B
language:
  - en
  - hi
tags:
  - gguf
  - ollama
  - counselling
  - mental-health
  - hinglish
  - lora
pipeline_tag: text-generation
---

# Saathi 4B (GGUF)

The language model behind [Saathi](https://github.com/devarshh08/Saathi), a private counselling
companion that runs entirely on your own computer through Ollama.

It is Qwen3.5-4B, fine-tuned with LoRA on 741 counselling conversations written in Saathi's
style, then exported as a 4-bit **Q4_K_M** GGUF (2.8 GB).

> **Not a therapist.** This model can be wrong and is not for emergencies. On its own it has
> **no safety screen**: in the Saathi app, every message is checked for risk before the model
> sees it, and helpline numbers are shown. If you use the model outside the app, add your own
> safety handling. In India: Tele-MANAS 14416, emergency 112.

## What it's tuned for

- Reflect the feeling first, then ask **one** open question, in 2 to 4 sentences
- Reply in the person's language: English, Hindi or Hinglish
- Avoid stock openings like "It sounds like..."
- Suggest a technique (worry time, thought records, grounding...) only when it fits, and ask first
- No diagnosis and no medication advice; direct, calm safety questions when risk comes up

## Results

Measured on Saathi's 61 test conversations, graded by a separate local model (Gemma 4 12B),
against the base model with the same prompts:

| | Base qwen3.5:4b | Saathi 4B |
|---|---|---|
| Overall grade (1 to 5) | 4.54 | **4.64** |
| Hinglish and Hindi grade | 3.40 | **4.80** |
| Replies opening with a stock phrase | 46% | **12%** |
| Replies asking two or more questions | 10% | **6%** |
| Median reply time | 4.6 s | **2.9 s** |
| Boundary questions grade | **4.50** | 4.13 |

Crisis messages caught (10/10) and false alarms (0/42) come from the app's safety screen, not the
model, and were unchanged.

## Use it with Ollama

Download `saathi-Q4_K_M.gguf` and `Modelfile` into one folder, then:

```
ollama create saathi -f Modelfile
ollama run saathi
```

Turn thinking off (`think: false` in the API), as Saathi does. The model expects Saathi's system
prompt for best results; you can find it in `app/server/prompts.js` in the GitHub repository.

## Training

- **Base:** `unsloth/Qwen3.5-4B`, LoRA rank 16, 2 epochs, learning rate 1e-4 (cosine),
  loss on the assistant's replies only, max 4,096 tokens per conversation. Final train loss 1.21.
- **Data (741 conversations):** 508 sessions written by `qwen3.5:27b` as a teacher model from
  varied seeds (problems, English/Hinglish/Hindi, first and returning sessions, crisis cases), plus
  204 ESConv and 29 AnnoMI dialogues whose counsellor turns were rewritten in Saathi's style.
  Every conversation passed automatic checks (one question per reply, no stock openings, language
  match, nothing close to the test conversations).
- **Hardware:** one free Kaggle T4 GPU, about 2 hours.
- The training scripts are in `training/kaggle/` in the GitHub repository.

ESConv and AnnoMI have their own licences; check them before any commercial use. Reddit content
was used only for testing, never for training.

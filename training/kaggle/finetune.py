# Saathi fine-tune. Runs on a Kaggle notebook with GPU T4 (one is enough) and internet on,
# with the output of the "saathi-training-data" notebook attached as input.
#
# LoRA on Qwen3.5-4B in 16-bit (Unsloth's recommendation for Qwen3.5; T4 has no bf16, so fp16),
# loss only on Saathi's replies, then export:
#   /kaggle/working/saathi-gguf_gguf/   Q4_K_M GGUF for Ollama on your PC (~2.8 GB; Unsloth adds the _gguf)
#   /kaggle/working/saathi-lora/   the LoRA adapter on its own (small backup)
import glob, json, os, random, subprocess, sys, time
os.environ.setdefault("CUDA_VISIBLE_DEVICES", "0")  # one T4 is plenty; Unsloth is simplest on a single GPU

T0 = time.time()
def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)

BASE = os.environ.get("BASE_MODEL", "unsloth/Qwen3.5-4B")
MAX_LEN = int(os.environ.get("MAX_LEN", "4096"))
EPOCHS = float(os.environ.get("EPOCHS", "2"))
TIME_LIMIT_H = float(os.environ.get("TIME_LIMIT_H", "8"))
SMOKE = int(os.environ.get("SMOKE", "0"))  # >0: train this many steps only, to check everything works

log("Installing Unsloth...")
subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--upgrade", "unsloth", "unsloth_zoo"], check=True)

import torch
from unsloth import FastLanguageModel
from unsloth.chat_templates import train_on_responses_only
from datasets import Dataset
from trl import SFTTrainer, SFTConfig
from transformers import TrainerCallback

# ---------------- data ----------------
files = glob.glob("/kaggle/input/**/train.jsonl", recursive=True)
if not files:
    raise SystemExit("train.jsonl not found. Attach the saathi-training-data notebook's output as input.")
rows = [json.loads(l) for l in open(files[0], encoding="utf-8")]
random.seed(3407)
random.shuffle(rows)
log(f"{len(rows)} conversations from {files[0]}")
by_source = {}
for r in rows:
    by_source[r["source"]] = by_source.get(r["source"], 0) + 1
log("by source:", by_source)

# ---------------- model ----------------
log(f"Loading {BASE}...")
model, tokenizer = FastLanguageModel.from_pretrained(
    model_name=BASE, max_seq_length=MAX_LEN, load_in_4bit=False, load_in_16bit=True, full_finetuning=False,
)
model = FastLanguageModel.get_peft_model(
    model, r=16, lora_alpha=16, lora_dropout=0, bias="none",
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    use_gradient_checkpointing="unsloth", random_state=3407, max_seq_length=MAX_LEN,
)
tok = getattr(tokenizer, "tokenizer", tokenizer)  # multimodal processors wrap the text tokenizer

def render(messages):
    try:
        return tok.apply_chat_template(messages, tokenize=False, enable_thinking=False)
    except TypeError:
        return tok.apply_chat_template(messages, tokenize=False)

texts = []
too_long = 0
for r in rows:
    t = render(r["messages"])
    if len(tok(t)["input_ids"]) > MAX_LEN:
        too_long += 1
        continue
    texts.append(t)
log(f"{len(texts)} examples fit in {MAX_LEN} tokens ({too_long} too long, skipped)")
print("----- example -----\n" + texts[0][-1500:] + "\n-------------------")

split = max(20, len(texts) // 50) if len(texts) >= 200 else max(1, len(texts) // 10)
train_ds = Dataset.from_dict({"text": texts[split:]})
eval_ds = Dataset.from_dict({"text": texts[:split]})

class TimeLimit(TrainerCallback):
    def on_step_end(self, args, state, control, **kw):
        if time.time() - T0 > TIME_LIMIT_H * 3600:
            log("Time limit reached, stopping training early.")
            control.should_training_stop = True

trainer = SFTTrainer(
    model=model,
    tokenizer=tok,
    train_dataset=train_ds,
    eval_dataset=eval_ds,
    args=SFTConfig(
        dataset_text_field="text",
        max_seq_length=MAX_LEN,
        per_device_train_batch_size=1,
        gradient_accumulation_steps=8,
        warmup_steps=20,
        num_train_epochs=EPOCHS,
        max_steps=SMOKE if SMOKE else -1,
        learning_rate=1e-4,
        lr_scheduler_type="cosine",
        logging_steps=10,
        eval_strategy="steps" if not SMOKE else "no",
        eval_steps=100,
        save_strategy="no",
        optim="adamw_8bit",
        weight_decay=0.01,
        fp16=not torch.cuda.is_bf16_supported(),
        bf16=torch.cuda.is_bf16_supported(),
        output_dir="/kaggle/tmp/outputs",
        report_to="none",
        seed=3407,
        dataset_num_proc=2,
    ),
    callbacks=[TimeLimit()],
)
# Learn only Saathi's replies, not the system prompt or the person's messages.
trainer = train_on_responses_only(trainer, instruction_part="<|im_start|>user\n", response_part="<|im_start|>assistant\n")

log("Training...")
stats = trainer.train()
log("Training done:", stats.metrics)

# ---------------- quick look ----------------
FastLanguageModel.for_inference(model)
probe = rows[0]["messages"][:1] + [{"role": "user", "content": "yaar aaj bahut bura din tha, boss ne sabke saamne daant diya"}]
# Same prompt shape Ollama sends with thinking off: the assistant turn opens with an empty think block.
try:
    prompt = tok.apply_chat_template(probe, tokenize=False, add_generation_prompt=True, enable_thinking=False)
except TypeError:
    prompt = render(probe) + "<|im_start|>assistant\n<think>\n\n</think>\n\n"
ids = tok(prompt, return_tensors="pt").to("cuda")
out = model.generate(**ids, max_new_tokens=150, temperature=0.7, do_sample=True)
print("----- sample reply -----\n" + tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True))

# ---------------- export ----------------
os.makedirs("/kaggle/working", exist_ok=True)
model.save_pretrained("/kaggle/working/saathi-lora")
tok.save_pretrained("/kaggle/working/saathi-lora")
log("Exporting GGUF (Q4_K_M)...")
model.save_pretrained_gguf("/kaggle/working/saathi-gguf", tokenizer, quantization_method="q4_k_m")
for f in glob.glob("/kaggle/working/saathi-gguf*/*.gguf"):
    log(f, f"{os.path.getsize(f) / 1e9:.2f} GB")
log(f"All done in {(time.time() - T0) / 3600:.1f} h")

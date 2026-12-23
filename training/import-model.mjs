// Turns the fine-tuned GGUF from Kaggle into an Ollama model on this PC.
//
//   node training/import-model.mjs <path-to.gguf> [name]      (name defaults to "saathi")
//
// Uses the same chat format as qwen3.5:4b (Ollama's qwen3.5 renderer and parser), so the app
// talks to it exactly as it talks to the base model. Ollama must be running.
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const gguf = process.argv[2] && path.resolve(process.argv[2]);
const name = process.argv[3] ?? 'saathi';
if (!gguf || !existsSync(gguf)) {
  console.error('Usage: node training/import-model.mjs <path-to.gguf> [name]');
  process.exit(1);
}

const dir = path.join(here, 'output', `modelfile-${name}`);
mkdirSync(dir, { recursive: true });
const modelfile = path.join(dir, 'Modelfile');
writeFileSync(
  modelfile,
  [
    `FROM ${gguf.replaceAll('\\', '/')}`,
    'TEMPLATE {{ .Prompt }}',
    'RENDERER qwen3.5',
    'PARSER qwen3.5',
    'PARAMETER presence_penalty 1.5',
    'PARAMETER temperature 0.7',
    'PARAMETER top_k 20',
    'PARAMETER top_p 0.95',
    'LICENSE """Fine-tuned from Qwen3.5-4B (Apache License 2.0, https://www.apache.org/licenses/LICENSE-2.0)."""',
    '',
  ].join('\n'),
);

const ollama = process.platform === 'win32' ? path.join(process.env.LOCALAPPDATA, 'Programs', 'Ollama', 'ollama.exe') : 'ollama';
console.log(`Creating Ollama model "${name}" from ${gguf} ...`);
execFileSync(ollama, ['create', name, '-f', modelfile], { stdio: 'inherit' });
console.log(`\nDone. Try it:  ollama run ${name} "hi"`);
console.log(`Evaluate it:   set SAATHI_MODEL=${name}, then in app/: node eval/run.mjs --label finetuned`);

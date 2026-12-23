"""Turns the fine-tuned GGUF from Kaggle into an Ollama model on this PC.

    python training/import_model.py <path-to.gguf> [name]      (name defaults to "saathi")

Uses the same chat format as qwen3.5:4b (Ollama's qwen3.5 renderer and parser), so the app talks to it
exactly as it talks to the base model. Ollama must be running.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    # An empty first argument counts as missing, as in the JS (`process.argv[2] && path.resolve(...)`).
    # os.path.abspath, like path.resolve, makes the path absolute without following links.
    gguf = Path(os.path.abspath(args[0])) if args and args[0] else None
    name = args[1] if len(args) > 1 else 'saathi'
    if gguf is None or not gguf.exists():
        print('Usage: python training/import_model.py <path-to.gguf> [name]', file=sys.stderr)
        sys.exit(1)

    out_dir = HERE / 'output' / f'modelfile-{name}'
    out_dir.mkdir(parents=True, exist_ok=True)
    modelfile = out_dir / 'Modelfile'
    modelfile.write_text(
        '\n'.join([
            f"FROM {str(gguf).replace(chr(92), '/')}",
            'TEMPLATE {{ .Prompt }}',
            'RENDERER qwen3.5',
            'PARSER qwen3.5',
            'PARAMETER presence_penalty 1.5',
            'PARAMETER temperature 0.7',
            'PARAMETER top_k 20',
            'PARAMETER top_p 0.95',
            'LICENSE """Fine-tuned from Qwen3.5-4B (Apache License 2.0, https://www.apache.org/licenses/LICENSE-2.0)."""',
            '',
        ]),
        encoding='utf-8',
        newline='\n',
    )

    if sys.platform == 'win32':
        ollama = str(Path(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Ollama', 'ollama.exe'))
    else:
        ollama = 'ollama'
    print(f'Creating Ollama model "{name}" from {gguf} ...')
    subprocess.run([ollama, 'create', name, '-f', str(modelfile)], check=True)
    print(f'\nDone. Try it:  ollama run {name} "hi"')
    print(f'Evaluate it:   set SAATHI_MODEL={name}, then: python -m saathi.evaluation.run --label finetuned')


if __name__ == '__main__':
    main()

"""Paths and settings shared by the whole app.

``config`` is the plain dict loaded from config.json at the repository root, with
keys exactly as written there (``config['companionName']``, ``config['contextTokens']``...).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

# SAATHI_ROOT points at the package root when running from the desktop bundle.
ROOT: Path = (
    Path(os.path.abspath(os.environ['SAATHI_ROOT']))
    if os.environ.get('SAATHI_ROOT')
    else Path(__file__).resolve().parents[1]
)
ROOT_DIR: Path = ROOT  # same thing; the JS called it ROOT_DIR
DIST_DIR: Path = ROOT / 'web' / 'dist'
KNOWLEDGE_DIR: Path = ROOT / 'knowledge'
INDEX_FILE: Path = KNOWLEDGE_DIR / 'index' / 'index.json'
CONFIG_FILE: Path = ROOT / 'config.json'

# THERAPIST_DATA_DIR lets tests use a throwaway case file instead of the real one.
# os.path.abspath is Node's path.resolve: purely textual, it doesn't follow junctions
# or turn a mapped drive letter into a network path as Path.resolve() can on Windows.
DATA_DIR: Path = (
    Path(os.path.abspath(os.environ['THERAPIST_DATA_DIR']))
    if os.environ.get('THERAPIST_DATA_DIR')
    else ROOT / 'therapist-data'
)

config: dict[str, Any] = json.loads(CONFIG_FILE.read_text(encoding='utf-8'))
# SAATHI_MODEL tries another chat model (e.g. a fine-tuned one in the evaluation) without editing config.json.
if os.environ.get('SAATHI_MODEL'):
    config['model'] = os.environ['SAATHI_MODEL']

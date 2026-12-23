import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));

export const APP_DIR = path.resolve(here, '..');
export const ROOT_DIR = path.resolve(APP_DIR, '..');
export const DIST_DIR = path.join(APP_DIR, 'dist');
export const KNOWLEDGE_DIR = path.join(ROOT_DIR, 'knowledge');
export const INDEX_FILE = path.join(KNOWLEDGE_DIR, 'index', 'index.json');
// THERAPIST_DATA_DIR lets tests use a throwaway case file instead of the real one.
export const DATA_DIR = process.env.THERAPIST_DATA_DIR
  ? path.resolve(process.env.THERAPIST_DATA_DIR)
  : path.join(ROOT_DIR, 'therapist-data');

export const config = JSON.parse(readFileSync(path.join(APP_DIR, 'config.json'), 'utf8'));
// SAATHI_MODEL tries another chat model (e.g. a fine-tuned one in the evaluation) without editing config.json.
if (process.env.SAATHI_MODEL) config.model = process.env.SAATHI_MODEL;

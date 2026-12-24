// Bundles the web interface into web/dist/. Run with --watch while developing.
//   cd web
//   npm run build        (or: npm run dev, to rebuild on every change)
// The Python server (python -m saathi) serves web/dist/.
import { cpSync, mkdirSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import * as esbuild from 'esbuild';

const here = path.dirname(fileURLToPath(import.meta.url));
const dist = path.join(here, 'dist');
const watch = process.argv.includes('--watch');

rmSync(dist, { recursive: true, force: true });
mkdirSync(dist, { recursive: true });
cpSync(path.join(here, 'index.html'), path.join(dist, 'index.html'));

const ctx = await esbuild.context({
  entryPoints: [path.join(here, 'src', 'main.jsx')],
  bundle: true,
  format: 'esm',
  outdir: path.join(dist, 'assets'),
  entryNames: 'app',
  assetNames: '[name]-[hash]',
  jsx: 'automatic',
  loader: { '.woff2': 'file', '.woff': 'file' },
  minify: !watch,
  sourcemap: watch,
  target: 'es2022',
  define: { 'process.env.NODE_ENV': JSON.stringify(watch ? 'development' : 'production') },
  logLevel: 'info',
});

if (watch) {
  await ctx.watch();
} else {
  await ctx.rebuild();
  await ctx.dispose();
}

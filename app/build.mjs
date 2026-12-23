// Bundles the web interface into dist/. Run with --watch while developing.
import { cpSync, mkdirSync, rmSync } from 'node:fs';
import * as esbuild from 'esbuild';

const watch = process.argv.includes('--watch');

rmSync('dist', { recursive: true, force: true });
mkdirSync('dist', { recursive: true });
cpSync('web/index.html', 'dist/index.html');

const ctx = await esbuild.context({
  entryPoints: ['web/src/main.jsx'],
  bundle: true,
  format: 'esm',
  outdir: 'dist/assets',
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

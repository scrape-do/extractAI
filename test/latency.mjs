// Latency of the AI layer per mode, on the stored corpus (no Scrape.do credits: HTML is replayed).
//   node test/latency.mjs            -> AI (first visit), AI+context (first visit), parser (repeat visit)
import { readFileSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const API = process.env.API || 'http://127.0.0.1:8765';
const man = JSON.parse(readFileSync(join(ROOT, 'corpus', 'manifest.json'), 'utf8')).filter((m) => m.ok);
const pages = man.map((m) => ({ url: m.url, file: join(ROOT, 'corpus', m.industry, m.host, m.file) }));
for (const [i, url] of ['https://www.schuh.co.uk/brands/ugg/', 'https://www.nefisyemektarifleri.com/mercimek-corbasi-tarifi/', 'https://www.marjin.com.tr/collections/kadin-bot'].entries()) {
  const f = join(ROOT, 'corpus', '_fails', `${i}.html`);
  if (existsSync(f)) pages.push({ url, file: f });
}

const post = async (body) => (await fetch(`${API}/api/run`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })).json();
const pct = (a, p) => { const s = [...a].sort((x, y) => x - y); return s[Math.min(s.length - 1, Math.floor(s.length * p))]; };

// warm-up (first CUDA call)
await post({ url: pages[0].url, html: readFileSync(pages[0].file, 'utf8'), ai: true, relearn: true });

const res = { ai: [], 'ai+context': [], parser: [] };
const slow = [];
for (const p of pages) {
  const html = readFileSync(p.file, 'utf8');
  const a = await post({ url: p.url, html, ai: true, relearn: true });
  const c = await post({ url: p.url, html, ai: true, context: true, relearn: true });
  const r = await post({ url: p.url, html, ai: true });
  for (const [k, x] of [['ai', a], ['ai+context', c], ['parser', r]]) {
    if (x.error || !x.trace) { console.log('ERR', k, p.url, x.error); continue; }
    res[k].push(x.trace.aiMs);
    if (x.trace.aiMs > 800) slow.push(`${k} ${x.trace.aiMs} ms ${(html.length / 1e6).toFixed(1)} MB ${p.url}`);
  }
  process.stdout.write('.');
}
console.log(`\n${pages.length} pages (HTML up to ${(Math.max(...pages.map((p) => readFileSync(p.file).length)) / 1e6).toFixed(1)} MB)`);
for (const [k, v] of Object.entries(res)) console.log(`${k.padEnd(11)} p50 ${pct(v, 0.5)} ms   p95 ${pct(v, 0.95)} ms   max ${Math.max(...v)} ms   under 0.4s: ${Math.round(100 * v.filter((x) => x < 400).length / v.length)}%   under 0.8s: ${Math.round(100 * v.filter((x) => x < 800).length / v.length)}%`);
if (slow.length) console.log('slower than 0.8 s:\n  ' + slow.join('\n  '));

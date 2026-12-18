// scrape-ai: Scrape.do + Laya (local open-source decision model) that turns HTML into JSON.
// Start: node server.mjs   ->  http://127.0.0.1:8765
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { run } from './lib/pipeline.mjs';
import { health, ensureService } from './lib/laya.mjs';
import { schemas, extractions } from './lib/db.mjs';

const PORT = Number(process.env.PORT || 8765);
const ROOT = dirname(fileURLToPath(import.meta.url));

const send = (res, code, body, type = 'application/json') => {
  res.writeHead(code, { 'content-type': type + '; charset=utf-8', 'cache-control': 'no-store' });
  res.end(type === 'application/json' ? JSON.stringify(body) : body);
};
const readBody = (req) => new Promise((ok, fail) => {
  let b = '';
  req.on('data', (c) => { b += c; if (b.length > 30e6) req.destroy(); });
  req.on('end', () => { try { ok(b ? JSON.parse(b) : {}); } catch (e) { fail(e); } });
});

createServer(async (req, res) => {
  const u = new URL(req.url, 'http://x');
  const p = u.pathname;
  try {
    if (req.method === 'GET' && p === '/') return send(res, 200, readFileSync(join(ROOT, 'public', 'index.html'), 'utf8'), 'text/html');
    if (req.method === 'GET' && p === '/api/health') return send(res, 200, await health());
    if (req.method === 'POST' && p === '/api/run') return send(res, 200, await run(await readBody(req)));
    // Scrape.do-style endpoint: same params as api.scrape.do plus ai=true (and optional question/questionType/options)
    if (req.method === 'GET' && p === '/api/scrape') {
      const g = (k) => u.searchParams.get(k);
      const on = (k) => /^(1|true|yes)$/i.test(g(k) || '');
      const r = await run({ token: g('token'), url: g('url'), superProxy: on('super'), render: on('render'), ai: on('ai') || on('context'), context: on('context'), relearn: on('relearn'),
        question: g('question') ? { text: g('question'), type: g('questionType') || 'noul', options: (g('options') || '').split(',').map((x) => x.trim()).filter(Boolean) } : null });
      if (!on('ai')) return send(res, r.trace.scrape.status || 200, r.html, 'text/html');
      return send(res, 200, { url: g('url'), status: r.trace.scrape.status, error: r.error, data: r.data, answer: r.answer,
        ai: { mode: r.trace.parser?.mode, context: r.trace.context, ms: r.trace.aiMs, site_type: r.trace.parser?.siteType, confidence: r.confidence, parser: r.trace.parser, laya: r.trace.laya, source: r.source },
        cost: { scrape_credits: Number(r.trace.scrape.headers?.['scrape.do-request-cost'] || 0) } });
    }
    if (req.method === 'GET' && p === '/api/schemas') return send(res, 200, schemas.list());
    if (req.method === 'GET' && p === '/api/extractions') return send(res, 200, extractions.recent(50));
    if (req.method === 'GET' && p === '/api/stats') return send(res, 200, extractions.stats());

    const sm = p.match(/^\/api\/schemas\/(\d+)$/);
    if (sm && req.method === 'PUT') { const b = await readBody(req); schemas.updateFields(+sm[1], b.fields); return send(res, 200, schemas.get(+sm[1])); }
    if (sm && req.method === 'DELETE') { schemas.remove(+sm[1]); return send(res, 200, { ok: true }); }
    const em = p.match(/^\/api\/extractions\/(\d+)$/);
    if (em && req.method === 'GET') return send(res, 200, extractions.get(+em[1]));

    send(res, 404, { error: 'not found' });
  } catch (e) {
    send(res, 500, { error: e.message });
  }
}).listen(PORT, '127.0.0.1', () => console.log(`scrape-ai on http://127.0.0.1:${PORT}  (Laya service starting...)`));
ensureService();

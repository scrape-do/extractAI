import { parse } from './laya.mjs';
import { scrape } from './scrapedo.mjs';
import { urlPattern } from './clean.mjs';
import { schemas, extractions } from './db.mjs';

export const CHECK_EVERY = Number(process.env.SCRAPE_AI_CHECK_EVERY || 100);

const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

// Full run: scrape -> (custom parser for this page structure | AI) -> save.
//   mode "ai"     : first page of a structure. Laya reads the page and builds the parser (field -> location).
//   mode "parser" : the parser answered every field it knows; Laya was only asked about the rest.
//   mode "check"  : every CHECK_EVERY parser runs, the AI re-reads the page from scratch and the
//                   parser is compared field by field; broken fields are re-learned.
export async function run({ token, url, html, superProxy, render, ai, context = false, question, relearn = false }) {
  const t0 = Date.now();
  const trace = { url };
  if (!url) throw new Error('URL is required');
  new URL(url); // throws on a malformed URL

  if (html) {
    trace.scrape = { source: 'pasted', htmlChars: html.length };
  } else {
    const s = await scrape({ token, url, superProxy, render });
    trace.scrape = { source: 'scrape.do', status: s.status, ms: s.ms, headers: s.headers, htmlChars: s.html.length };
    html = s.html;
    if (!s.ok) return { trace, html, error: `Scrape.do returned ${s.status}` };
  }
  if (!ai) return { trace, html };

  const pattern = urlPattern(url);
  const known = relearn ? null : schemas.byPattern(pattern);
  const q = question && question.text && question.text.trim() ? question : null;
  const dueCheck = known && (known.parser_runs + 1) % CHECK_EVERY === 0;

  let r = await parse({ html, url, memory: known ? { site_type: known.site_type, locators: known.fields } : null, question: q, verify: context });
  let mode = known ? 'parser' : 'ai';
  let check = null;

  if (dueCheck) {
    // AI re-reads the page without the parser; compare the fields the parser owns
    const fresh = await parse({ html, url, memory: null, question: null });
    const broken = Object.keys(known.fields).filter((f) => fresh.data[f] != null && !same(r.data[f], fresh.data[f]));
    check = { broken, compared: Object.keys(known.fields).length };
    schemas.checked(known.id, broken);
    if (broken.length) {
      for (const f of broken) { r.data[f] = fresh.data[f]; r.source[f] = 'ai-check (parser was wrong)'; if (fresh.locators[f]) r.locators[f] = fresh.locators[f]; else delete known.fields[f]; }
    }
    mode = 'check';
  }

  // parser = known locations, updated with whatever was (re)learned on this page
  const locators = { ...(known?.fields || {}), ...r.locators };
  if (check) for (const f of check.broken) if (!r.locators[f]) delete locators[f];
  const saved = schemas.upsert({ pattern, site_type: r.site_type, page_type: null, description: null, fields: locators, model: 'laya', sample_url: url });
  schemas.touch(saved.id);
  if (known) schemas.parserRun(saved.id);

  const fromParser = Object.values(r.source).filter((s) => s === 'memory').length;
  const healed = known ? Object.keys(known.fields).filter((f) => r.source[f] && r.source[f] !== 'memory') : [];
  trace.parser = { pattern, id: saved.id, mode, siteType: r.site_type, siteConfidence: r.site_confidence, fieldsFromParser: fromParser,
    fieldsKnown: Object.keys(locators).length, healed, runs: (known?.parser_runs || 0) + (known ? 1 : 0), nextCheckIn: CHECK_EVERY - (((known?.parser_runs || 0) + (known ? 1 : 0)) % CHECK_EVERY), check };
  trace.laya = { ms: r.trace.ms, calls: r.trace.laya_calls + (check ? 1 : 0), candidates: r.trace.candidates, verify: r.trace.verify };
  trace.context = Boolean(context);

  const id = extractions.add({ url, pattern, schema_id: saved.id, question: q ? JSON.stringify(q) : null, data: { ...r.data, _source: r.source, _answer: r.answer },
    model: `laya:${mode}`, html_chars: html.length, prompt_chars: 0, prompt_tokens: trace.laya.calls, output_tokens: null, llm_ms: r.trace.ms });
  trace.savedAs = id;
  trace.totalMs = Date.now() - t0;
  trace.aiMs = trace.totalMs - (trace.scrape.ms || 0);
  extractions.metrics(id, { mode, context, total_ms: trace.aiMs, scrape_ms: trace.scrape.ms, site_type: r.site_type,
    fields_filled: Object.entries(r.data).filter(([k, v]) => v != null && !(Array.isArray(v) && !v.length) && !k.startsWith('_')).length,
    rejected: (r.trace.verify?.rejected || []).length });

  return { trace, html, schema: saved, data: r.data, source: r.source, answer: r.answer, confidence: r.confidence };
}

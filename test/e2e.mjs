// End-to-end check against a temporary database:
//   1. first page of a pattern  -> schema learned + extraction
//   2. second page, same pattern -> cached schema, extraction only
//   3. question note             -> answer field
// HTML comes from Scrape.do when SCRAPE_DO_TOKEN is set, otherwise straight from the site.
import { tmpdir } from 'node:os';
import { join } from 'node:path';
process.env.SCRAPE_AI_DB = join(tmpdir(), `scrape-ai-test-${Date.now()}.db`);
const { run } = await import('../lib/pipeline.mjs');

const model = process.env.SCRAPE_AI_MODEL || 'gemma4:12b';
const token = process.env.SCRAPE_DO_TOKEN;
const pages = (process.argv.slice(2).length ? process.argv.slice(2) : [
  'https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html',
  'https://books.toscrape.com/catalogue/tipping-the-velvet_999/index.html',
]);

const getHtml = async (url) => token ? undefined : (await fetch(url)).text();
const ok = (c, msg) => { console.log(`${c ? 'PASS' : 'FAIL'}  ${msg}`); if (!c) process.exitCode = 1; };

for (const [i, url] of pages.entries()) {
  const question = i === pages.length - 1 ? 'Is this item in stock, and how many are available?' : '';
  const r = await run({ token, url, html: await getHtml(url), ai: true, model, question });
  if (r.error) { ok(false, `${url}: ${r.error}`); continue; }
  console.log(`\n${url}\n  schema ${r.trace.schema.cached ? 'CACHED' : 'NEW'} ${r.trace.schema.pattern}  fields: ${r.schema.fields.map((f) => f.name).join(', ')}`);
  console.log(`  clean ${r.trace.clean.htmlChars} -> ${r.trace.clean.cleanedChars} chars; extract ${r.trace.extract.promptTokens} in / ${r.trace.extract.outputTokens} out, ${(r.trace.extract.ms / 1000).toFixed(1)}s`);
  console.log('  data', JSON.stringify(r.data));
  if (r.answer) console.log('  answer', r.answer);
  ok(i === 0 ? !r.trace.schema.cached : r.trace.schema.cached, i === 0 ? 'first page learns a schema' : 'later page reuses the cached schema');
  ok(Object.values(r.data).some((v) => v !== null && !(Array.isArray(v) && !v.length)), 'extraction filled some fields');
  if (question) ok(typeof r.answer === 'string' && r.answer.length > 0, 'question answered');
}

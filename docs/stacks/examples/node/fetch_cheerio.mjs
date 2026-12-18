// A Node scraper (built-in fetch + cheerio) that keeps its own link-following and hands field reading to scrape-ai.
//
//   node fetch_cheerio.mjs http://127.0.0.1:8777/journal/ > posts.jsonl
//
// cheerio only finds the links; scrape-ai reads every post. axios or got work the same way: send response text.
import * as cheerio from "cheerio";
import { Client, ScrapeAIError, record } from "../scrape-ai-client.mjs";

const ai = new Client();
const start = process.argv[2];

async function fetchText(url) {
  const r = await fetch(url, { signal: AbortSignal.timeout(30_000) });
  if (!r.ok) throw new Error(`fetch ${url}: HTTP ${r.status}`);
  return { html: await r.text(), url: r.url };
}

const $ = cheerio.load((await fetchText(start)).html);
const links = $("a.post-link").map((_, a) => new URL($(a).attr("href"), start).href).get();
for (const link of links) {             // one at a time: the service parses one page at a time anyway
  try {
    const page = await fetchText(link);
    console.log(JSON.stringify(record(await ai.parse(page.html, page.url, "news_article"), page.url)));
  } catch (e) {
    console.log(JSON.stringify({ url: link, error: e instanceof ScrapeAIError ? e.message : String(e) }));
  }
}

// Builds a test corpus of real HTML across industries, fetched through Scrape.do.
// Per site: fetch a listing/search page, pull detail links from it, fetch DETAILS of them
// (same URL pattern, so the schema cache gets exercised). Fetches escalate when blocked:
// plain -> super -> super+render.
//   node test/build-corpus.mjs [--only host1,host2] [--details 2]
// Token: SCRAPE_DO_TOKEN env, or this repo's .env (never printed).
import { readFileSync, writeFileSync, mkdirSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { scrape } from '../lib/scrapedo.mjs';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const OUT = join(ROOT, 'corpus');
const arg = (k, d) => { const i = process.argv.indexOf(k); return i > -1 ? process.argv[i + 1] : d; };
const DETAILS = Number(arg('--details', 2));
const ONLY = arg('--only', '')?.split(',').filter(Boolean);

const ENV_FILE = join(ROOT, '.env');
const token = process.env.SCRAPE_DO_TOKEN || (existsSync(ENV_FILE) ? readFileSync(ENV_FILE, 'utf8') : '')
  .match(/^SCRAPE_DO_TOKEN=(.*)$/m)?.[1]?.trim().replace(/^["']|["']$/g, '');
if (!token) { console.error("SCRAPE_DO_TOKEN not found (the environment, or this repo's .env)"); process.exit(1); }

export const SITES = [
  // e-commerce / marketplaces
  { industry: 'ecommerce', seed: 'https://www.amazon.com/s?k=wireless+earbuds', detail: /\/dp\/[A-Z0-9]{10}/ },
  { industry: 'ecommerce', seed: 'https://www.walmart.com/search?q=coffee+maker', detail: /\/ip\/[^?#]+\/\d+/ },
  { industry: 'ecommerce', seed: 'https://www.ebay.com/sch/i.html?_nkw=mechanical+keyboard', detail: /\/itm\/\d+/ },
  { industry: 'ecommerce', seed: 'https://www.etsy.com/search?q=ceramic+mug', detail: /\/listing\/\d+/ },
  { industry: 'ecommerce', seed: 'https://www.bestbuy.com/site/searchpage.jsp?st=laptop', detail: /\/site\/[^?#]+\.p/ },
  { industry: 'fashion', seed: 'https://www.asos.com/search/?q=jacket', detail: /\/prd\/\d+/ },
  { industry: 'fashion', seed: 'https://www.nike.com/w/mens-shoes-nik1zy7ok', detail: /\/t\/[^?#]+/ },
  // real estate
  { industry: 'real-estate', seed: 'https://www.zillow.com/austin-tx/', detail: /\/homedetails\/[^?#]+/ },
  { industry: 'real-estate', seed: 'https://www.realtor.com/realestateandhomes-search/Austin_TX', detail: /\/realestateandhomes-detail\/[^?#]+/ },
  { industry: 'real-estate', seed: 'https://www.rightmove.co.uk/property-for-sale/London.html', detail: /\/properties\/\d+/ },
  // travel & local
  { industry: 'travel', seed: 'https://www.tripadvisor.com/Hotels-g60763-New_York_City_New_York-Hotels.html', detail: /\/Hotel_Review-[^?#]+\.html/ },
  { industry: 'travel', seed: 'https://www.booking.com/city/fr/paris.html', detail: /\/hotel\/fr\/[^?#]+\.html/ },
  { industry: 'local', seed: 'https://www.yelp.com/search?find_desc=pizza&find_loc=Austin%2C+TX', detail: /\/biz\/[^?#]+/ },
  // jobs
  { industry: 'jobs', seed: 'https://weworkremotely.com/categories/remote-full-stack-programming-jobs', detail: /\/remote-jobs\/[^?#]+/ },
  { industry: 'jobs', seed: 'https://www.indeed.com/jobs?q=data+engineer&l=Remote', detail: /\/viewjob\?jk=[a-f0-9]+|\/rc\/clk\?jk=[a-f0-9]+/ },
  // news & media
  { industry: 'news', seed: 'https://www.bbc.com/news', detail: /\/news\/articles\/[a-z0-9]+/ },
  { industry: 'news', seed: 'https://www.theguardian.com/world', detail: /\/world\/20\d\d\/[a-z]{3}\/\d\d\/[^?#]+/ },
  { industry: 'news', seed: 'https://apnews.com/hub/technology', detail: /\/article\/[^?#]+/ },
  // reviews / B2B software
  { industry: 'reviews', seed: 'https://www.trustpilot.com/categories/electronics_technology', detail: /\/review\/[^?#/]+/ },
  { industry: 'saas', seed: 'https://www.capterra.com/project-management-software/', detail: /\/p\/\d+\/[^?#/]+/ },
  // food
  { industry: 'food', seed: 'https://www.allrecipes.com/recipes/17562/dinner/', detail: /\/recipe\/\d+\/[^?#]+/ },
  // automotive
  { industry: 'automotive', seed: 'https://www.cars.com/shopping/results/?stock_type=used&makes[]=toyota&maximum_distance=all&zip=78701', detail: /\/vehicledetail\/[a-f0-9-]+/ },
  // entertainment
  { industry: 'entertainment', seed: 'https://www.imdb.com/chart/top/', detail: /\/title\/tt\d+\/?$/ },
  { industry: 'entertainment', seed: 'https://store.steampowered.com/search/?term=strategy', detail: /\/app\/\d+\/[^?#]+/ },
  { industry: 'entertainment', seed: 'https://www.goodreads.com/list/show/1.Best_Books_Ever', detail: /\/book\/show\/\d+[^?#]*/ },
  { industry: 'events', seed: 'https://www.eventbrite.com/d/ny--new-york/events/', detail: /\/e\/[^?#]+-\d+/ },
  // finance
  { industry: 'finance', seed: 'https://finance.yahoo.com/markets/stocks/most-active/', detail: /\/quote\/[A-Z.\-]+\/?$/ },
  { industry: 'finance', seed: 'https://coinmarketcap.com/', detail: /\/currencies\/[a-z0-9-]+\/?$/ },
  // dev / education / reference / apps
  { industry: 'software', seed: 'https://pypi.org/search/?q=web+scraping', detail: /\/project\/[^/?#]+\/?$/ },
  { industry: 'education', seed: 'https://www.coursera.org/search?query=python', detail: /\/learn\/[^?#/]+/ },
  { industry: 'reference', seed: 'https://en.wikipedia.org/wiki/List_of_largest_companies_by_revenue', detail: /\/wiki\/[A-Z][^:?#]+$/ },
  { industry: 'apps', seed: 'https://play.google.com/store/apps/category/PRODUCTIVITY', detail: /\/store\/apps\/details\?id=[\w.]+/ },
];

const BLOCKED = /captcha|access denied|robot check|are you a (human|robot)|px-captcha|cf-chl|verify you are human|unusual traffic|request unsuccessful/i;
const looksBlocked = (r) => !r.ok || r.html.length < 4000 || (r.html.length < 60000 && BLOCKED.test(r.html));
const LEVELS = [{ superProxy: false, render: false }, { superProxy: true, render: false }, { superProxy: true, render: true }];

async function fetchEscalating(url, startLevel = 0, needLinks) {
  let last;
  for (let i = startLevel; i < LEVELS.length; i++) {
    try {
      const r = await scrape({ token, url, ...LEVELS[i], timeoutMs: 150000 });
      last = { ...r, level: i };
      if (!looksBlocked(r) && (!needLinks || needLinks(r.html).length)) return last;
    } catch (e) { last = { ok: false, status: 0, html: '', error: e.message, level: i, headers: {} }; }
  }
  return { ...last, failed: true };
}

const host = (u) => new URL(u).hostname.replace(/^www\./, '');
function detailLinks(html, seed, re) {
  const out = new Set();
  for (const m of html.matchAll(/href\s*=\s*["']([^"']+)["']/gi)) {
    let u;
    try { u = new URL(m[1].replace(/&amp;/g, '&'), seed); } catch { continue; }
    if (host(u.href) !== host(seed)) continue;
    const path = u.pathname + u.search;
    const hit = path.match(re);
    if (!hit) continue;
    // keep query only when the pattern needs it (job ids, app ids)
    out.add(re.source.includes('\\?') ? u.origin + hit[0] : u.origin + u.pathname);
  }
  return [...out];
}

const LEVEL_NAME = ['plain', 'super', 'super+render'];
const manifestPath = join(OUT, 'manifest.json');
const manifest = existsSync(manifestPath) ? JSON.parse(readFileSync(manifestPath, 'utf8')) : [];
const save = (entry, html) => {
  const dir = join(OUT, entry.industry, entry.host);
  mkdirSync(dir, { recursive: true });
  writeFileSync(join(dir, entry.file), html);
  const i = manifest.findIndex((m) => m.url === entry.url);
  if (i > -1) manifest[i] = entry; else manifest.push(entry);
  writeFileSync(manifestPath, JSON.stringify(manifest, null, 1));
};

async function doSite(s) {
  const h = host(s.seed);
  const log = (msg) => console.log(`[${s.industry}/${h}] ${msg}`);
  const seedRes = await fetchEscalating(s.seed, 0, (html) => detailLinks(html, s.seed, s.detail));
  const cost = (r) => Number(r.headers?.['scrape.do-request-cost'] || 0);
  const entry = (url, r, kind, file) => ({ industry: s.industry, host: h, kind, url, file, status: r.status, level: LEVEL_NAME[r.level], cost: cost(r), bytes: r.html.length, ok: !r.failed });
  save(entry(s.seed, seedRes, 'listing', 'listing.html'), seedRes.html);
  const links = detailLinks(seedRes.html, s.seed, s.detail);
  log(`listing ${seedRes.status} ${LEVEL_NAME[seedRes.level]} ${seedRes.html.length}B ${seedRes.failed ? 'BLOCKED/NO-LINKS' : ''} -> ${links.length} detail links`);
  let n = 0;
  for (const url of links) {
    if (n >= DETAILS) break;
    const r = await fetchEscalating(url, Math.max(0, seedRes.level - 1));
    save(entry(url, r, 'detail', `detail-${n + 1}.html`), r.html);
    log(`detail ${r.status} ${LEVEL_NAME[r.level]} ${r.html.length}B ${r.failed ? 'BLOCKED' : 'ok'} ${url}`);
    n++;
  }
}

const sites = SITES.filter((s) => !ONLY?.length || ONLY.includes(host(s.seed)));
const queue = [...sites];
await Promise.all(Array.from({ length: 5 }, async () => { while (queue.length) await doSite(queue.shift()); }));

const ok = manifest.filter((m) => m.ok);
console.log(`\n${ok.length}/${manifest.length} pages ok, ${new Set(ok.map((m) => m.host)).size} sites, ${new Set(ok.map((m) => m.industry)).size} industries, credits ${manifest.reduce((a, m) => a + m.cost, 0)}`);

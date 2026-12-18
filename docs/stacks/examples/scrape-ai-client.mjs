// A small client for scrape-ai's HTTP service (minimal/), shared by the guides in docs/stacks/. Node 18+, no packages.
//
//   import { Client, record } from "./scrape-ai-client.mjs";
//   const ai = new Client();                                   // settings from the environment (below)
//   const answer = await ai.parse(html, url, "news_article");  // POST /v1/parse
//   const row = record(answer, url);                           // one flat record per page, ready to store
//
// Settings: the same environment variables as scrape_ai_client.py:
//   SCRAPE_AI_URL (http://127.0.0.1:8080), SCRAPE_AI_ENDPOINTS ("news_article=http://article:8080,..."),
//   SCRAPE_AI_TOKEN, SCRAPE_AI_TIMEOUT (300 s), SCRAPE_AI_RETRIES (3), SCRAPE_AI_MIN_CONF (0.8).
// Retried: connection errors and timeouts, 429, 502, 504, and 503 while the models load. Not retried: 400, 401, 403,
// 413, 500, and 503 "no model serves X here" or "no model for X is installed here" (no model for that page type).

const RETRY_STATUS = new Set([429, 502, 503, 504]);

export class ScrapeAIError extends Error {
  constructor(status, detail, retryable) {
    super(status ? `HTTP ${status}: ${detail}` : `no answer: ${detail}`);
    Object.assign(this, { status, detail, retryable });
  }
}

function parseEndpoints(text) {
  const out = {};
  for (const pair of (text || "").split(",")) {
    const i = pair.indexOf("=");
    if (i > 0) out[pair.slice(0, i).trim()] = pair.slice(i + 1).trim().replace(/\/+$/, "");
  }
  return out;
}

export class Client {
  constructor({ url, endpoints, token, timeout, retries } = {}) {
    const env = process.env;
    this.url = (url || env.SCRAPE_AI_URL || "http://127.0.0.1:8080").replace(/\/+$/, "");
    this.endpoints = endpoints ?? parseEndpoints(env.SCRAPE_AI_ENDPOINTS);
    this.token = token ?? env.SCRAPE_AI_TOKEN ?? "";
    this.timeout = Number(timeout || env.SCRAPE_AI_TIMEOUT || 300) * 1000;
    this.retries = Number(retries ?? (env.SCRAPE_AI_RETRIES || 3));
  }

  base(pageType) {
    return this.endpoints[pageType] || this.url;
  }

  // POST /v1/parse. extra: use_markup; for listing_page also entity, engine, confidence, include_lids.
  parse(html, url, pageType, extra = {}) {
    return this.#post(pageType, "/v1/parse", { page_type: pageType, url, html, ...extra });
  }

  // POST /v1/scrape (the autoparser tier); "auto" lets the service pick the page type (needs the router there).
  scrape(html, url, pageType = "auto") {
    return this.#post(pageType, "/v1/scrape", { page_type: pageType, url, html });
  }

  async healthz(pageType) {
    const r = await fetch(this.base(pageType) + "/healthz", { signal: AbortSignal.timeout(10000) });
    return { status: r.status, body: await r.json() };
  }

  async waitReady(pageType, timeoutS = 600) {
    const end = Date.now() + timeoutS * 1000;
    for (;;) {
      try {
        const { status, body } = await this.healthz(pageType);
        if (status === 200) return body;
      } catch { /* not up yet */ }
      if (Date.now() > end) throw new Error(`${this.base(pageType)} not ready after ${timeoutS} s`);
      await new Promise((r) => setTimeout(r, 2000));
    }
  }

  async #post(pageType, path, body) {
    const headers = { "content-type": "application/json" };
    if (this.token) headers.authorization = `Bearer ${this.token}`;
    for (let attempt = 0; ; attempt++) {
      let err;
      try {
        const r = await fetch(this.base(pageType) + path, {
          method: "POST", headers, body: JSON.stringify(body), signal: AbortSignal.timeout(this.timeout),
        });
        if (r.ok) return await r.json();
        const text = await r.text();
        let detail = text.slice(0, 300);
        try { const b = JSON.parse(text); detail = b.error ?? b.detail ?? detail; } catch { /* not JSON */ }  // "error" and "detail" (older: one)
        const loading = r.status === 503 && String(detail).includes("loading");
        err = new ScrapeAIError(r.status, detail, RETRY_STATUS.has(r.status) && (r.status !== 503 || loading));
      } catch (e) {
        if (e instanceof ScrapeAIError) throw e;
        err = new ScrapeAIError(null, `${e.name}: ${e.cause?.code || e.message}`, true);
      }
      if (!err.retryable || attempt >= this.retries) throw err;
      await new Promise((r) => setTimeout(r, Math.min(30, 2 ** attempt) * 1000 + Math.random() * 1000));
    }
  }
}

// One flat record per page for storage: the values, where they came from, and what to review.
export function record(answer, url, minConf = Number(process.env.SCRAPE_AI_MIN_CONF || 0.8)) {
  const meta = answer.metadata || {};
  const review = [];
  if (meta.page_type_mismatch) review.push("page_type_mismatch");
  let confidence;
  if (answer.page_type === "listing_page" || (answer.data && "lists" in answer.data)) {
    confidence = answer.confidence;                           // list pages: sure, likely, flagged or unrated
    if (confidence === "flagged") review.push("list_flagged");
  } else {
    confidence = meta.fieldConfidence || {};
    for (const [k, v] of Object.entries(confidence).sort()) if (v !== null && v < minConf) review.push(`low:${k}`);
  }
  return {
    url, page_type: meta.page_type || answer.page_type, model: meta.model, route: meta.route ?? null,
    data: answer.data, confidence, sources: meta.sources, review,
    page_type_mismatch: meta.page_type_mismatch ?? null, ms: meta.ms?.total ?? null,
  };
}

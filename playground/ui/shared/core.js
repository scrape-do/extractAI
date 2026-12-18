/* Laya playground core, the engine of the Scrape.do page (ui/play). Plain JS, no build step.
   It owns the state, the local server's API (/pg/*), the event stream, the settings (a drawer with Save and Cancel),
   the AI provider, the sites, the in-page demo, the theme, the 2D | 3D map switch, the map's tooltips and the panels
   the page shows (result, sites, log). A page supplies the map as window.PGViz2D and window.PGViz3D (or one
   window.PGViz; see VIZ below) and the elements below by id; a missing id is skipped.

   VIZ (what this file calls on window.PGViz):
     build(root, models) · apply(view) · reset() · go(rid, path, site, kind) · done(rid) · setSub(id, text)
     setScores(scores, win) · clearScores() · setStack(site, n, N) · checkChip(kind, state, detail)
     parserSites(sites) · setK(K, pulse, toGo, site) · setKLabel(text, site) · setState(id, cls, on) · flash(id)
     writer(working, text) · select(id) · focusNode(id) · event(e) (optional, every event) · speed · onNodeClick
   Node ids: url, fetch, router, m:<model id>, pick, result, stack, writer, checks, parser, kloop. */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));
  const byId = (id) => document.getElementById(id);
  const on = (id, ev, fn) => { const el = typeof id === "string" ? byId(id) : id; if (el) el.addEventListener(ev, fn); return el; };
  const setText = (id, t) => { const el = byId(id); if (el) el.textContent = t; };
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const clip = (s, n) => { s = String(s == null ? "" : s); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
  const num = (v, d) => (v == null || v === "" || isNaN(+v) ? d : +v);
  const pick = (o, ...ks) => { if (!o) return undefined; for (const k of ks) if (o[k] !== undefined && o[k] !== null) return o[k]; return undefined; };
  const ICON = (n, c) => (window.PGIcons ? window.PGIcons.svg(n, c) : "");
  const MARK = (i, s) => (window.PGIcons ? window.PGIcons.mark(i, s) : "");
  const REDUCED = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };
  const NOOP = new Proxy({}, { get: (t, k) => (k === "speed" ? 1 : () => {}) });
  /* the map. A page may carry two (window.PGViz2D, window.PGViz3D) and a 2D | 3D switch, or one (window.PGViz). Every
     call goes through VIEW, which keeps the last state each call drew: a switch builds the other map in the same slot
     and redraws that state, so no event is lost and nothing restarts. */
  const VIEW = (() => {
    const mods = () => ({ "2d": window.PGViz2D, "3d": window.PGViz3D });
    const fresh = () => ({ sub: {}, scores: null, stack: null, k: null, chips: {}, psites: null, writer: null, states: {}, sel: null, view: null });
    let cur = null, curName = null, speed = 1, click = null, root = null, models = null, rec = fresh();
    const active = () => cur || window.PGViz || NOOP;
    function replay(v) {
      if (rec.view) v.apply(rec.view);
      Object.keys(rec.sub).forEach((id) => v.setSub(id, rec.sub[id]));
      if (rec.scores) v.setScores(rec.scores[0], rec.scores[1]);
      if (rec.stack) v.setStack(rec.stack[0], rec.stack[1], rec.stack[2]);
      if (rec.k) { if (rec.k[0] === "setK") v.setK(rec.k[1], false, rec.k[2], rec.k[3]); else v.setKLabel(rec.k[1], rec.k[2]); }
      Object.keys(rec.chips).forEach((k) => v.checkChip(k, rec.chips[k][0], rec.chips[k][1]));
      if (rec.psites) v.parserSites(rec.psites);
      if (rec.writer) v.writer(rec.writer[0], rec.writer[1]);
      Object.values(rec.states).forEach((x) => v.setState(x[0], x[1], x[2]));
      if (rec.sel) v.select(rec.sel);
    }
    return {
      names: () => Object.keys(mods()).filter((n) => mods()[n]),
      current: () => curName,
      mount(r, ms, name) { root = r; models = ms; rec = fresh(); const m = mods()[name] || mods()["3d"] || mods()["2d"]; if (m) { cur = m; curName = mods()[name] ? name : (mods()["3d"] ? "3d" : "2d"); } if (active() !== NOOP) { active().build(r, ms); active().onNodeClick = click; active().speed = speed; } },
      use(name) { const m = mods()[name]; if (!m || !root) return false; cur = m; curName = name; m.build(root, models); m.onNodeClick = click; m.speed = speed; replay(m); return true; },
      build(r, ms) { this.mount(r, ms, curName || "3d"); },
      apply(v) { rec.view = v; return active().apply(v); },
      reset() { const v = rec.view; rec = fresh(); rec.view = v; return active().reset(); },
      setSub(id, t) { rec.sub[id] = t; return active().setSub(id, t); },
      setScores(sc, win) { rec.scores = [sc, win]; return active().setScores(sc, win); },
      clearScores() { rec.scores = null; return active().clearScores(); },
      setStack(site, n, N) { rec.stack = [site, n, N]; return active().setStack(site, n, N); },
      setK(k, pulse, toGo, site) { rec.k = ["setK", k, toGo, site]; return active().setK(k, pulse, toGo, site); },
      setKLabel(t, site) { rec.k = ["setKLabel", t, site]; return active().setKLabel(t, site); },
      checkChip(k, st, d) { rec.chips[k] = [st, d]; return active().checkChip(k, st, d); },
      parserSites(x) { rec.psites = x; return active().parserSites(x); },
      writer(w, t) { rec.writer = [w, t]; return active().writer(w, t); },
      setState(id, cls, on) { rec.states[id + "|" + cls] = [id, cls, on]; return active().setState(id, cls, on); },
      select(id) { rec.sel = id; return active().select(id); },
      go: (...a) => active().go(...a), done: (...a) => active().done(...a), flash: (...a) => active().flash(...a),
      event: (...a) => (active().event ? active().event(...a) : undefined), focusNode: (...a) => active().focusNode(...a),
      get speed() { return speed; }, set speed(v) { speed = v; active().speed = v; },
      get onNodeClick() { return click; }, set onNodeClick(fn) { click = fn; active().onNodeClick = fn; }
    };
  })();
  const Viz = () => VIEW;

  /* ---------------- words: readable labels for raw names (the raw name stays in a tooltip and in the JSON) ---------------- */
  const FIELD_LABELS = { sku: "SKU", url: "URL", id: "ID", in_stock: "In stock", review_count: "Review count", original_price: "Original price",
    item_url: "Item URL", item_title: "Item title", item_price: "Item price", next_page: "Next page", employment_type: "Employment type",
    page_type: "Page type", og_image: "Image (og)", jsonld: "JSON-LD" };
  function label(name) {
    if (!name) return "";
    if (FIELD_LABELS[name]) return FIELD_LABELS[name];
    const s = String(name).replace(/[_.]+/g, " ").trim();
    return s.charAt(0).toUpperCase() + s.slice(1);
  }
  const ROUTE_LABEL = { laya: "Laya", parser: "Parser", both: "Parser + Laya check", none: "None", listing: "List engine" };
  // how minimal picked a page's key (live mode; its metadata.resolution.chosen_by)
  const KEY_HOW = { pattern: "the site's only template", signature: "the page's structure", url_hint: "the site's URL words", router: "the router", new: "a new template" };
  const KEY_SHORT = { pattern: "template", signature: "structure", url_hint: "URL words", router: "router", new: "new template" };
  const STATE_LABEL = { learning: "Learning", building: "Writing a parser", serving: "Parser serves", repairing: "Repairing", degraded: "Degraded", "laya only": "Laya only", listing: "List engine" };
  const STATE_MAP = { learning: "learning", building: "building", active: "serving", serving: "serving", repairing: "repairing", repair: "repairing", checking: "serving", new: "learning", degraded: "degraded", laya_only: "laya only" };
  const normState = (s) => (s ? STATE_MAP[String(s).toLowerCase()] || String(s).toLowerCase() : s);
  const CHECK_LABEL = { samples: "Samples", shots: "Screenshots", backend: "Backend referee", laya2: "Laya double check" };

  const PROVIDERS = {
    openai: { label: "OpenAI", hint: "GPT models", ph: "a GPT model id" },
    google: { label: "Google", hint: "Gemini models", ph: "a Gemini model id" },
    local: { label: "Local model", hint: "Ollama, vLLM, LM Studio", ph: "e.g. qwen2.5-coder:7b" }
  };
  const FALLBACK_MODELS = [
    ["ecommerce_product", "Product", ["title", "price", "original_price", "currency", "in_stock", "rating", "review_count", "brand", "sku", "description", "image", "breadcrumbs"]],
    ["real_estate_listing", "Real-estate listing", ["title", "price", "currency", "address", "bedrooms", "bathrooms", "area", "description", "image"]],
    ["listing_page", "List pages", ["items", "item_url", "item_title", "item_price", "next_page"]],
    ["news_article", "Article", ["headline", "author", "published", "section", "body", "image"]],
    ["job_posting", "Job posting", ["title", "company", "location", "salary", "employment_type", "posted"]],
    ["vehicle_listing", "Vehicle ad", ["title", "price", "make", "model", "year", "mileage", "fuel"]],
    ["hotel_or_travel", "Hotel or stay", ["name", "price", "address", "rating", "amenities"]],
    ["local_business", "Business or place", ["name", "address", "phone", "hours", "rating"]],
    ["reviews", "Reviews", ["author", "rating", "date", "text"]],
    ["event", "Event", ["name", "start", "venue", "price", "organizer"]],
    ["discussion", "Discussion", ["title", "author", "posted", "replies", "body"]],
    ["router", "Page-type router", ["page_type"]]
  ].map(([id, name, fields]) => ({ id, name, fields, kind: id === "router" ? "router" : "page_type", enabled: true, loaded: false }));
  const SCORE_ALIAS = { listing_page: "list_page", list_page: "listing_page" };
  const SHORT = { "Real-estate listing": "Real estate", "Business or place": "Business", "Hotel or stay": "Hotel", "List pages": "List page", "Job posting": "Job", "Vehicle ad": "Vehicle", "Page-type router": "Router", "None of the types": "None" };

  const DEFAULT_CONFIG = () => ({
    router: { enabled: true }, models: {}, use_markup: true, fetch: { mode: "live" },
    autoparser: { n_learn: 10, k_start: 25, k_ladder: [10, 25, 50, 100, 200], double_check: { enabled: false, at_request: null, method: "both" }, screenshots: { enabled: true, pages: 3 } },
    llm: { provider: "local", models: { openai: "", google: "", local: "" }, base_url: "http://127.0.0.1:11434/v1", keys: { openai: null, google: null, local: null } }
  });
  const clone = (o) => JSON.parse(JSON.stringify(o));

  const S = {
    // public: the public demo (server.py --public marks the page): no settings, locked config, runs join a queue
    public: document.documentElement.classList.contains("pg-public"), pubType: "auto",
    online: false, mock: false, health: null,
    models: [], config: DEFAULT_CONFIG(), draft: null,
    manualType: null,
    sites: {}, siteOrder: [],
    counters: { requests: 0, laya: 0, parser: 0, saved_pct: 0, jobs: 0, cost_usd: 0 },
    urls: [],
    running: false, demo: false, paused: false, demoDone: false, player: null,
    lastEventAt: 0, cur: {},
    last: { rid: null, url: null, host: null, key: null, result: null, scores: null, win: null, options: null, pick: null, fetch: null },
    writer: { state: "idle", key: null, attempts: [], jobs: [] },
    checks: {}, shots: [], kHist: [], layaChecks: [], wj: {}, checkKey: null,
    recorded: [], recording: false, selected: null, resView: "fields",
    speed: 2, theme: "auto", skill: null
  };
  const PREF = "sdo-pg.";
  const store = { get: (k, d) => { try { const v = localStorage.getItem(PREF + k); return v == null ? d : v; } catch (_) { return d; } },
    set: (k, v) => { try { localStorage.setItem(PREF + k, v); } catch (_) {} } };

  /* ---------------- helpers ---------------- */
  function toast(msg, bad) {
    const box = byId("toasts"); if (!box) return;
    const t = document.createElement("div");
    t.className = "toast" + (bad ? " bad" : "");
    t.setAttribute("role", bad ? "alert" : "status");
    t.textContent = msg;
    box.appendChild(t);
    setTimeout(() => t.remove(), bad ? 6500 : 3400);
  }
  async function api(method, path, body) {
    const opt = { method, headers: {} };
    if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
    const r = await fetch(path, opt);
    const txt = await r.text();
    let data = null;
    try { data = txt ? JSON.parse(txt) : null; } catch (_) { data = { raw: txt }; }
    if (r.status === 401 && S.public) { location.assign("/login"); }  // public demo: the session ended
    if (!r.ok) {
      const msg = (data && (data.detail || data.error || data.message)) || `${r.status} ${r.statusText}`;
      const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      err.status = r.status; throw err;
    }
    return data;
  }
  function deepMerge(a, b) {
    if (b == null || typeof b !== "object" || Array.isArray(b)) return b === undefined ? a : b;
    const out = Object.assign({}, a || {});
    for (const k in b) out[k] = (a && typeof a[k] === "object" && !Array.isArray(a[k]) && a[k] !== null) ? deepMerge(a[k], b[k]) : b[k];
    return out;
  }
  function hostOf(u) { try { return new URL(u).host; } catch (_) { return String(u || "").replace(/^https?:\/\//, "").split("/")[0]; } }
  function pathOf(u) { try { const x = new URL(u); return (x.pathname + x.search) || "/"; } catch (_) { return u; } }
  function modelName(id) { const m = S.models.find((x) => x.id === id); if (m) return m.name; if (id === "none") return "None of the types"; if (id === "list_page") return "List pages"; return id ? label(id) : "?"; }
  function shortName(id) { const n = modelName(id); return SHORT[n] || clip(n, 12); }
  function scoresToModels(sc) {
    const out = {};
    for (const k in sc) out[k] = sc[k];
    S.models.forEach((m) => { if (out[m.id] == null && SCORE_ALIAS[m.id] && sc[SCORE_ALIAS[m.id]] != null) out[m.id] = sc[SCORE_ALIAS[m.id]]; });
    return out;
  }
  function modelIdOf(x) { if (!x) return x; if (S.models.some((m) => m.id === x)) return x; return SCORE_ALIAS[x] && S.models.some((m) => m.id === SCORE_ALIAS[x]) ? SCORE_ALIAS[x] : x; }
  function fmtClock(t) { const d = t ? new Date(t > 1e12 ? t : t * 1000) : new Date(); return d.toTimeString().slice(0, 8); }
  function fmtDur(s) { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); }
  const cfgA = () => S.config.autoparser || DEFAULT_CONFIG().autoparser;
  function ensureSite(key, host) {
    if (!key) return null;
    let s = S.sites[key];
    const parts = String(key).split("|");
    if (!s) {
      const i = S.siteOrder.length;
      s = S.sites[key] = { key, host: host || parts[0], idx: i, letter: String.fromCharCode(65 + (i % 26)), page_type: parts[1] || null, state: "learning", n: 0, n_learn: cfgA().n_learn, k: null, overlap: [], laya_n: 0, parser_n: 0, parser_version: null, urls: [], since: 0 };
      S.siteOrder.push(key);
    } else if (host && (!s.host || s.host === key)) s.host = host;
    return s;
  }
  const siteList = () => S.siteOrder.map((k) => S.sites[k]);
  const siteMark = (s, size) => (s ? `<span class="sitemark m${s.idx % 6}" title="${esc(s.host)}">${MARK(s.idx, size || 11)}</span>` : "");

  /* ---------------- status pill, banner, now line ---------------- */
  function setPill(kind, text) {
    const p = byId("conn-pill"); if (!p) return;
    p.className = "pill " + kind;
    const sp = p.querySelector("span:last-child") || p;
    sp.textContent = text;
  }
  function refreshPill() {
    if (S.demo) return setPill("play", S.paused ? "Demo paused" : "Demo playing");
    if (S.demoDone) return setPill("idle", "Demo finished");
    if (!S.online) return setPill("bad", "Server offline");
    if (S.mock) return setPill(S.running ? "play" : "idle", S.running ? "Example run playing" : "Mock server");
    if (S.health && S.health.loading && S.health.loading.length) return setPill("idle", "Loading " + shortName(S.health.loading[0]) + "…");
    return setPill("live", "Live" + (S.health && S.health.device ? " · " + S.health.device : "") + (S.running ? " · running" : ""));
  }
  function banner(html) {
    const b = byId("banner"); if (!b) return;
    if (!html) { b.hidden = true; b.innerHTML = ""; return; }
    b.innerHTML = html; b.hidden = false;
  }
  function setNow(text, type, site) {
    const nt = byId("now-text");
    if (nt) nt.innerHTML = (site ? siteMark(site, 11) + " " : "") + esc(text);
    setText("now-step", type ? `request ${S.counters.requests || 0}` : "");
    const nd = byId("now-dot"); if (nd) nd.classList.toggle("live", !!(S.running || (S.demo && !S.paused)));
  }

  /* ---------------- boot ---------------- */
  async function boot() {
    try { S.urls = JSON.parse(store.get("urls", "[]")); } catch (_) { S.urls = []; }
    if (!Array.isArray(S.urls)) S.urls = [];
    S.speed = num(store.get("speed", "2"), 2);
    // ?theme=light|dark|auto picks the theme for this visit (a recording, a link); the stored choice stays until a click
    S.theme = ((location.search.match(/[?&]theme=(light|dark|auto)\b/i) || [])[1] || "").toLowerCase() || store.get("theme", "auto");
    applyTheme();
    try { S.health = await api("GET", "/pg/health"); S.online = true; S.mock = !!S.health.mock; } catch (e) { S.online = false; }
    if (S.online) {
      try { S.models = await api("GET", "/pg/models"); } catch (e) { S.models = []; }
      try { S.config = deepMerge(DEFAULT_CONFIG(), await api("GET", "/pg/config")); } catch (e) { toast("Could not read the settings: " + e.message, true); }
    }
    if (!Array.isArray(S.models) || !S.models.length) S.models = FALLBACK_MODELS.slice();
    S.models.forEach((m) => { if (S.config.models[m.id] === undefined) S.config.models[m.id] = m.enabled !== false; });
    S.manualType = store.get("type", "") || (S.models.find((m) => m.kind !== "router") || {}).id;
    const root = byId("viz");
    if (root) { VIEW.mount(root, S.models, document.documentElement.dataset.view === "2d" ? "2d" : "3d"); Viz().onNodeClick = onMapClick; }
    if (VIEW.current()) document.documentElement.dataset.view = VIEW.current();
    markView();
    loadTips();
    buildSettingsForm();
    renderSites(); renderCounters(); renderSiteCards(); renderLegend(); renderResult(); renderLog();
    applyConfig();
    syncRunButtons();
    if (S.online) {
      try {
        const st0 = await api("GET", "/pg/state");
        if (st0 && st0.running) {
          const back = await api("GET", "/pg/events/recent?n=400");
          if (Array.isArray(back)) back.forEach((ev) => { if (ev.seq != null) S.lastSeq = ev.seq; ingest(ev); });
        } else {
          const back = await api("GET", "/pg/events/recent?n=1");
          if (Array.isArray(back) && back.length && back[back.length - 1].seq != null) S.lastSeq = back[back.length - 1].seq;
        }
      } catch (_) { /* an older server */ }
      openEvents();
      pollState(true);
      banner(S.health && S.health.note ? `<b>Note from the server:</b> ${esc(S.health.note)}` : null);
    } else {
      banner(S.public ? `The demo server is not answering right now. This page reconnects by itself; <b>Demo</b> plays without it.`
        : `The local server is not answering. Start it from the scrape-ai folder: <code>.venv/Scripts/python.exe playground/server.py --mock</code>. This page reconnects by itself; <b>Demo</b> plays without it.`);
      const retry = setInterval(async () => {
        if (S.demo) return;
        try { await api("GET", "/pg/health"); clearInterval(retry); location.reload(); } catch (_) { /* still down */ }
      }, 5000);
    }
    refreshPill();
    document.documentElement.classList.add("pg-ready");
  }

  let es = null, esRetry = 0;
  const EVENT_TYPES = ["request.start", "fetch.done", "router.scores", "model.options", "model.pick", "result", "stack.update", "writer.start", "writer.attempt", "writer.done", "check.result", "shot.ready", "parser.active", "laya.check", "k.change", "repair.start", "error", "run.start", "run.done", "run.end", "run.stopped", "run.reset", "route", "state.change", "writer.call.start", "writer.call", "model.loading", "model.loaded", "model.unloaded", "parser.rollback"];
  function openEvents() {
    if (es) es.close();
    if (!window.EventSource) return;
    es = new EventSource("/pg/events" + (S.lastSeq != null ? "?since=" + S.lastSeq : ""));
    const onMsg = (m) => {
      let d;
      try { d = JSON.parse(m.data); } catch (_) { return; }
      if (!d) return;
      if (!d.type && m.type && m.type !== "message") d.type = m.type;
      if (d.seq != null && S.public) {  // the public demo: a visitor's events come from several threads, a little out of order
        S.seenSeq = S.seenSeq || new Set();
        if (S.seenSeq.has(d.seq)) return;
        S.seenSeq.add(d.seq); if (S.seenSeq.size > 4000) S.seenSeq = new Set(Array.from(S.seenSeq).slice(-2000));
        S.lastSeq = Math.max(S.lastSeq == null ? 0 : S.lastSeq, d.seq);
      } else if (d.seq != null) { if (S.lastSeq != null && d.seq <= S.lastSeq) return; S.lastSeq = d.seq; }
      if (S.demo) return; // the demo owns the view while it plays
      if (S.recording) S.recorded.push(d);
      ingest(d);
    };
    es.onmessage = onMsg;
    EVENT_TYPES.forEach((t) => es.addEventListener(t, onMsg));
    es.onopen = () => { esRetry = 0; if (!S.online) { S.online = true; refreshPill(); } };
    es.onerror = () => {
      if (es.readyState === 2) {
        esRetry++;
        setTimeout(async () => {
          try { await api("GET", "/pg/health"); S.online = true; banner(null); openEvents(); }
          catch (_) { S.online = false; refreshPill(); if (esRetry < 20) setTimeout(openEvents, 3000); }
        }, 1500);
      }
    };
  }
  let pollTimer = 0;
  async function pollState(once) {
    clearTimeout(pollTimer);
    if (!S.online || S.demo) return;
    try { mergeState(await api("GET", "/pg/state")); } catch (_) { /* transient */ }
    const idle = Date.now() - S.lastEventAt > 8000;
    if (S.running && idle && S.lastEventAt) { S.running = false; S.recording = false; syncRunButtons(); }
    if (!once || S.running) pollTimer = setTimeout(() => pollState(false), S.running ? 1200 : 4000);
  }
  function mergeState(st) {
    if (!st || S.demo) return;
    if (st.counters) S.counters = Object.assign({}, S.counters, st.counters);
    if (Array.isArray(st.sites)) {
      st.sites.forEach((x) => {
        const s = ensureSite(x.key || x.host, x.host);
        if (!s) return;
        ["page_type", "state", "n_learn", "k", "laya_n", "parser_n", "parser_version", "checks_n", "cost_usd", "note", "last_url"].forEach((k) => { if (x[k] !== undefined && x[k] !== null) s[k] = x[k]; });
        if (x.stack != null) s.n = x.stack; else if (x.n != null && s.n == null) s.n = x.n;
        if (x.n != null) s.req_n = x.n;
        s.state = normState(s.state);
        if (Array.isArray(x.overlap)) s.overlap = x.overlap.slice(-40);
      });
    }
    if (typeof st.running === "boolean" && !st.running && S.running && Date.now() - S.lastEventAt > 3000) { S.running = false; syncRunButtons(); }
    if (st.public && st.queue && st.queue.position > 0 && S.running) setNow(`Your run waits in the queue: ${st.queue.position === 1 ? "it is next" : st.queue.position - 1 + " ahead of it"}.`);
    renderCounters(); renderSiteCards(); renderLegend();
    Viz().parserSites(siteList().filter((s) => s.parser_version));
  }

  /* ---------------- theme: follows the system until the user picks; remembered ---------------- */
  const sysDark = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : { matches: false, addEventListener() {} };
  function applyTheme() {
    const t = S.theme === "light" || S.theme === "dark" ? S.theme : (sysDark.matches ? "dark" : "light");
    document.documentElement.dataset.theme = t;
    document.documentElement.dataset.themePref = S.theme;
    const b = byId("btn-theme");
    if (b) {
      const nextT = { auto: "light", light: "dark", dark: "auto" }[S.theme] || "light";
      const word = { auto: "Auto", light: "Light", dark: "Dark" }[S.theme] || "Auto";
      b.innerHTML = ICON(S.theme === "auto" ? "auto" : S.theme === "dark" ? "moon" : "sun") + `<span class="btn-t">${word}</span>`;
      b.setAttribute("aria-label", `Theme: ${word}${S.theme === "auto" ? " (follows your system, now " + t + ")" : ""}. Switch to ${nextT}.`);
      b.title = `Theme: ${word}${S.theme === "auto" ? " (follows your system)" : ""}. Click for ${nextT}.`;
    }
  }
  function cycleTheme() {
    S.theme = { auto: "light", light: "dark", dark: "auto" }[S.theme] || "light"; store.set("theme", S.theme); applyTheme();
    try { const u = new URL(location.href); if (u.searchParams.has("theme")) { u.searchParams.set("theme", S.theme); history.replaceState(history.state, "", u); } } catch (_) {}
  }
  if (sysDark.addEventListener) sysDark.addEventListener("change", () => { if (S.theme === "auto") applyTheme(); });

  /* ---------------- settings drawer: edits a draft; Save sends it, Cancel drops it ---------------- */
  let drawerReturn = null;
  function buildSettingsForm() {
    const box = byId("set-models");
    const pts = S.models.filter((m) => m.kind !== "router");
    if (box) {
      box.innerHTML = pts.map((m) => `<label class="mchip" title="${esc(m.name)}: ${esc((m.fields || []).map(label).join(", "))}${m.note ? " · " + esc(m.note) : ""}"><input type="checkbox" data-model="${esc(m.id)}"><span>${esc(m.name)}</span>${m.state === "not live" ? `<em class="tag" title="${esc(m.note || "")}">${/no pack/.test(m.note || "") ? "no pack yet" : /not installed|no models folder|does not exist/.test(m.note || "") ? "not installed" : "mock only"}</em>` : ""}</label>`).join("");
    }
    const opts = pts.map((m) => `<option value="${esc(m.id)}">${esc(m.name)}</option>`).join("");
    const st = byId("set-type"); if (st) st.innerHTML = opts;
    const rt = byId("run-type"); if (rt) rt.innerHTML = `<option value="auto">Auto (router)</option>` + opts;
  }
  function draftOf() { return S.draft || S.config; }
  function fillForm() {
    const c = draftOf(), a = c.autoparser || DEFAULT_CONFIG().autoparser;
    const set = (id, prop, v) => { const el = byId(id); if (el) el[prop] = v; };
    set("set-router", "checked", !!c.router.enabled);
    const mr = byId("row-manual-type"); if (mr) mr.hidden = !!c.router.enabled;
    if (S.manualType) set("set-type", "value", S.manualType);
    let n = 0, t = 0;
    $$("#set-models input[data-model]").forEach((i) => { const v = c.models[i.dataset.model] !== false; i.checked = v; i.closest(".mchip").classList.toggle("off", !v); t++; if (v) n++; });
    setText("models-on", `${n} of ${t} on`);
    set("set-nlearn", "value", a.n_learn);
    set("set-kstart", "value", a.k_start);
    const lad = a.k_ladder && a.k_ladder.length ? a.k_ladder : [a.k_start];
    if (document.activeElement !== byId("set-ladder")) set("set-ladder", "value", lad.join(", "));
    const lv = byId("ladder-view"); if (lv) lv.innerHTML = lad.map((k, i) => `${i ? '<i aria-hidden="true">›</i>' : ""}<span class="${+k === +a.k_start ? "on" : ""}">${esc(k)}</span>`).join("");
    const dc = a.double_check || {};
    set("set-double", "checked", !!dc.enabled);
    const rd = byId("row-double"); if (rd) rd.hidden = !dc.enabled;
    set("set-double-at", "value", dc.at_request == null ? "" : dc.at_request);
    $$("#set-double-method [role=radio]").forEach((b) => { const v = b.dataset.v === (dc.method || "both"); b.setAttribute("aria-checked", String(v)); b.tabIndex = v ? 0 : -1; });
    const sh = a.screenshots || {};
    set("set-shots", "checked", !!sh.enabled);
    const rs = byId("row-shots"); if (rs) rs.hidden = !sh.enabled;
    set("set-shots-pages", "value", sh.pages || 3);
    set("set-markup", "checked", !!c.use_markup);
    $$("#set-fetch [role=radio]").forEach((b) => { const v = b.dataset.v === ((c.fetch && c.fetch.mode) || "live"); b.setAttribute("aria-checked", String(v)); b.tabIndex = v ? 0 : -1; });
    renderProviders();
    const dn = byId("demo-note");
    if (dn) {
      if (S.demo && S.demoSettings) {
        const D = S.demoSettings;
        dn.hidden = false;
        dn.textContent = `The demo plays with its own recorded settings (parser start ${D.n_learn}, K ladder ${(D.k_ladder || []).join(", ")}). What you set here applies to your own runs.`;
      } else dn.hidden = true;
    }
    markDirty();
  }
  function markDirty() {
    const n = S.draft ? diffCount(S.config, S.draft) : 0;
    const el = byId("save-state");
    if (el && !el.dataset.busy) el.textContent = n ? `${n} change${n > 1 ? "s" : ""} not saved yet` : "";
    const sb = byId("btn-save"); if (sb) sb.disabled = !n;
  }
  function diffCount(a, b) {
    let n = 0;
    const walk = (x, y) => {
      if (x === y) return;
      if (x && y && typeof x === "object" && typeof y === "object" && !Array.isArray(x) && !Array.isArray(y)) { for (const k of new Set(Object.keys(x).concat(Object.keys(y)))) { if (k === "keys") continue; walk(x[k], y[k]); } return; }
      if (JSON.stringify(x) !== JSON.stringify(y)) n++;
    };
    walk(a, b);
    return n;
  }
  function editDraft(part) {
    if (!S.draft) S.draft = clone(S.config);
    S.draft = deepMerge(S.draft, part);
    fillForm();
  }
  function openDrawer(tab) {
    if (S.public) return;  // the public demo's settings are locked on the server
    const d = byId("drawer"); if (!d) return;
    S.draft = clone(S.config);
    provEditing = null;
    drawerReturn = document.activeElement;
    d.hidden = false;
    const sc = byId("scrim"); if (sc) sc.hidden = false;
    document.documentElement.classList.add("drawer-open");
    if (tab) selectDrawerTab(tab);
    fillForm();
    const st = byId("save-state"); if (st) { delete st.dataset.busy; st.className = "save-state"; }
    markDirty();
    setTimeout(() => { const f = d.querySelector("[role=tab][aria-selected=true]") || d.querySelector("button, input"); if (f) f.focus(); }, 30);
  }
  function closeDrawer() {
    const d = byId("drawer"); if (!d || d.hidden) return;
    d.hidden = true;
    const sc = byId("scrim"); if (sc) sc.hidden = true;
    document.documentElement.classList.remove("drawer-open");
    S.draft = null;
    fillForm();
    if (drawerReturn && drawerReturn.focus) drawerReturn.focus();
  }
  async function saveDraft() {
    if (!S.draft) { closeDrawer(); return; }
    const body = {};
    ["router", "models", "use_markup", "fetch", "autoparser"].forEach((k) => { body[k] = S.draft[k]; });
    body.llm = { provider: S.draft.llm.provider, models: S.draft.llm.models, base_url: S.draft.llm.base_url };
    const st = byId("save-state");
    if (!S.online) {
      S.config = deepMerge(S.config, body);
      applyConfig(); closeDrawer();
      toast("Saved in this page only: the server is offline");
      return;
    }
    if (st) { st.dataset.busy = "1"; st.textContent = "Saving…"; }
    try {
      const full = await api("POST", "/pg/config", body);
      if (full && typeof full === "object") S.config = deepMerge(DEFAULT_CONFIG(), full);
      if (st) delete st.dataset.busy;
      applyConfig(); closeDrawer();
      toast("Settings saved on the local server");
    } catch (e) {
      if (st) { delete st.dataset.busy; st.textContent = "Not saved: " + e.message; st.className = "save-state bad"; }
    }
  }
  /* quick switches outside the drawer (the Page type list by the URLs): saved at once */
  async function patchConfig(part) {
    S.config = deepMerge(S.config, part);
    applyConfig();
    if (!S.online) return;
    try {
      const full = await api("POST", "/pg/config", part);
      if (full && typeof full === "object") S.config = deepMerge(DEFAULT_CONFIG(), full);
      applyConfig();
    } catch (e) { toast("Not saved: " + e.message, true); }
  }
  function applyConfig() {
    fillForm();
    const rt = byId("run-type"); if (rt) rt.value = S.config.router.enabled ? "auto" : (S.manualType || "auto");
    Viz().apply(vizView());
    Viz().setSub("fetch", S.public ? "via Scrape.do" : fetchWord((S.config.fetch && S.config.fetch.mode) || "live"));
    refreshTip();
  }
  const fetchWord = (m) => ({ live: "live fetch", replay: "stored pages", html: "your HTML" }[m] || m);
  function vizView() {
    const c = S.config, a = cfgA(), D = S.demo && S.demoSettings ? S.demoSettings : null;
    const prov = (c.llm && c.llm.provider) || "local";
    return {
      router: !!c.router.enabled, models: c.models || {}, manualType: S.manualType, manualLabel: S.manualType ? shortName(S.manualType) : "",
      markup: !!c.use_markup, shots: !!(a.screenshots && a.screenshots.enabled), double: a.double_check || { enabled: false },
      nLearn: D ? D.n_learn : a.n_learn, k: D ? D.k_start : a.k_start, ladder: D ? D.k_ladder : (a.k_ladder || [a.k_start]),
      provider: S.public ? "Open model" : (PROVIDERS[prov] || { label: prov }).label, providerModel: (c.llm && c.llm.models && c.llm.models[prov]) || "",
      fetchMode: (c.fetch && c.fetch.mode) || "live", demo: !!S.demo
    };
  }
  function bindSettings() {
    on("btn-settings", "click", () => openDrawer());
    $$("[data-close-drawer]").forEach((b) => b.addEventListener("click", closeDrawer));
    on("scrim", "click", closeDrawer);
    on("btn-save", "click", saveDraft);
    on("set-router", "change", (e) => editDraft({ router: { enabled: e.target.checked }, models: { router: e.target.checked } }));
    on("set-type", "change", (e) => { S.manualType = e.target.value; store.set("type", S.manualType); applyConfig(); });
    on("set-models", "change", (e) => { const i = e.target.closest("input[data-model]"); if (i) editDraft({ models: { [i.dataset.model]: i.checked } }); });
    const numSet = (id, fn) => on(id, "change", (e) => {
      const inp = e.target; const raw = String(inp.value).trim();
      if (raw === "" && inp.dataset.allowEmpty) { editDraft(fn(null)); return; }
      let v = Math.round(num(raw, +inp.min || 1)); v = Math.max(+inp.min || 1, Math.min(+inp.max || 9999, v)); inp.value = v; editDraft(fn(v));
    });
    numSet("set-nlearn", (v) => ({ autoparser: { n_learn: v } }));
    numSet("set-kstart", (v) => { const lad = ((draftOf().autoparser || {}).k_ladder || []).filter((k) => k > v); return { autoparser: { k_start: v, k_ladder: [v].concat(lad) } }; });
    numSet("set-double-at", (v) => ({ autoparser: { double_check: { at_request: v } } }));
    numSet("set-shots-pages", (v) => ({ autoparser: { screenshots: { pages: v } } }));
    $$(".stepper button[data-for]").forEach((b) => b.addEventListener("click", () => {
      const inp = byId(b.dataset.for); if (!inp) return;
      inp.value = Math.max(+inp.min || 1, Math.min(+inp.max || 9999, num(inp.value, +inp.min || 1) + (+b.dataset.step)));
      inp.dispatchEvent(new Event("change"));
    }));
    on("set-ladder", "change", (e) => {
      const lad = e.target.value.split(/[,\s>→›]+/).map((x) => parseInt(x, 10)).filter((x) => x > 0);
      if (!lad.length) { toast("The K ladder needs at least one whole number", true); fillForm(); return; }
      const sorted = Array.from(new Set(lad)).sort((a, b) => a - b);
      editDraft({ autoparser: { k_ladder: sorted, k_start: sorted.includes(num((draftOf().autoparser || {}).k_start, 0)) ? draftOf().autoparser.k_start : sorted[0] } });
    });
    on("set-double", "change", (e) => editDraft({ autoparser: { double_check: { enabled: e.target.checked, at_request: e.target.checked && (draftOf().autoparser.double_check || {}).at_request == null ? 12 : (draftOf().autoparser.double_check || {}).at_request } } }));
    $$("#set-double-method [role=radio]").forEach((b) => b.addEventListener("click", () => editDraft({ autoparser: { double_check: { method: b.dataset.v } } })));
    on("set-shots", "change", (e) => editDraft({ autoparser: { screenshots: { enabled: e.target.checked } } }));
    on("set-markup", "change", (e) => editDraft({ use_markup: e.target.checked }));
    $$("#set-fetch [role=radio]").forEach((b) => b.addEventListener("click", () => editDraft({ fetch: { mode: b.dataset.v } })));
    // radio groups: arrow keys move and select (roving tabindex)
    $$("[role=radiogroup]").forEach((g) => g.addEventListener("keydown", (e) => {
      const keys = ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End"];
      if (!keys.includes(e.key)) return;
      const bs = $$("[role=radio]", g); const i = bs.indexOf(document.activeElement); if (i < 0) return;
      let j = e.key === "Home" ? 0 : e.key === "End" ? bs.length - 1 : (i + (["ArrowRight", "ArrowDown"].includes(e.key) ? 1 : bs.length - 1)) % bs.length;
      bs[j].focus(); bs[j].click(); e.preventDefault();
    }));
    // drawer tabs
    $$("#drawer [role=tab]").forEach((t) => {
      t.addEventListener("click", () => selectDrawerTab(t.id));
      t.addEventListener("keydown", (e) => {
        const ts = $$("#drawer [role=tab]"); const i = ts.indexOf(t);
        let j = null;
        if (["ArrowRight", "ArrowDown"].includes(e.key)) j = (i + 1) % ts.length;
        else if (["ArrowLeft", "ArrowUp"].includes(e.key)) j = (i + ts.length - 1) % ts.length;
        else if (e.key === "Home") j = 0; else if (e.key === "End") j = ts.length - 1;
        if (j == null) return;
        selectDrawerTab(ts[j].id); ts[j].focus(); e.preventDefault();
      });
    });
    // the drawer is modal: Tab stays inside, Esc cancels
    on("drawer", "keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); closeDrawer(); return; }
      if (e.key !== "Tab") return;
      const f = $$("#drawer button:not([disabled]), #drawer input:not([disabled]):not([type=hidden]), #drawer select:not([disabled]), #drawer textarea, #drawer summary, #drawer [tabindex='0']").filter((x) => x.offsetParent !== null && !x.closest("[hidden]"));
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { last.focus(); e.preventDefault(); }
      else if (!e.shiftKey && document.activeElement === last) { first.focus(); e.preventDefault(); }
    });
  }
  function selectDrawerTab(id) {
    $$("#drawer [role=tab]").forEach((t) => {
      const sel = t.id === id;
      t.setAttribute("aria-selected", String(sel)); t.tabIndex = sel ? 0 : -1;
      const p = byId(t.getAttribute("aria-controls")); if (p) p.hidden = !sel;
    });
    if (id === "tab-writer") loadSkill();
  }

  /* ---------------- AI provider for the parser writer ---------------- */
  let provEditing = null;
  function renderProviders() {
    const box = byId("providers"); if (!box) return;
    const c = (draftOf().llm) || DEFAULT_CONFIG().llm;
    const keys = (S.config.llm && S.config.llm.keys) || {};
    const active = c.provider || "local";
    if (!provEditing || !PROVIDERS[provEditing]) provEditing = active;
    box.innerHTML = Object.keys(PROVIDERS).map((p) => {
      const P = PROVIDERS[p], key = keys[p], model = (c.models && c.models[p]) || "";
      return `<button type="button" class="prov" role="radio" aria-checked="${p === active}" data-p="${p}" tabindex="${p === active ? 0 : -1}">
        <span class="pn">${esc(P.label)}${p === active ? '<span class="act">In use</span>' : ""}</span>
        <span class="pm">${esc(model || P.hint)}</span>
        <span class="pk">${ICON("key")}${key ? esc(key) : (p === "local" ? "no key needed" : "no key yet")}</span>
      </button>`;
    }).join("");
    $$(".prov", box).forEach((b) => b.addEventListener("click", () => { provEditing = b.dataset.p; editDraft({ llm: { provider: b.dataset.p } }); }));
    renderProvEdit();
  }
  function renderProvEdit() {
    const box = byId("prov-edit"); if (!box) return;
    const c = (draftOf().llm) || DEFAULT_CONFIG().llm;
    const keys = (S.config.llm && S.config.llm.keys) || {};
    const p = provEditing || c.provider, P = PROVIDERS[p], key = keys[p], model = (c.models && c.models[p]) || "";
    const prevTest = box.querySelector(".testres");
    const focusId = document.activeElement && box.contains(document.activeElement) ? document.activeElement.id : null;
    box.innerHTML = `
      <label class="field"><span>${esc(P.label)}: model</span><input type="text" id="pv-model" value="${esc(model)}" placeholder="${esc(P.ph)}" spellcheck="false" autocomplete="off"></label>
      ${p === "local" ? `<label class="field"><span>Base URL (any OpenAI-compatible server)</span><input type="url" id="pv-base" value="${esc(c.base_url || "")}" placeholder="http://127.0.0.1:11434/v1" spellcheck="false"></label>` : ""}
      <div class="field"><span>${esc(P.label)}: API key${p === "local" ? " (optional)" : ""}</span>
        ${key ? `<div class="keyshow"><span>${ICON("key")}<code>${esc(key)}</code></span><button type="button" class="btn small danger" id="pv-del">Remove key</button></div>` : `<div class="keyshow none">No key stored for ${esc(P.label)}</div>`}
        <div class="keyrow"><input type="password" id="pv-key" placeholder="${key ? "Paste a new key to replace it" : "Paste the key"}" autocomplete="off" spellcheck="false" aria-label="${esc(P.label)} API key"><button type="button" class="btn small" id="pv-save">Save key</button></div>
      </div>
      <div class="row"><button type="button" class="btn small" id="pv-test">Test connection</button><span class="hint">One tiny call, only when you click.</span></div>`;
    if (prevTest && prevTest.dataset.p === p) box.appendChild(prevTest);
    on("pv-model", "change", (e) => editDraft({ llm: { models: { [p]: e.target.value.trim() } } }));
    on("pv-base", "change", (e) => editDraft({ llm: { base_url: e.target.value.trim() } }));
    on("pv-save", "click", () => saveKey(p));
    on("pv-key", "keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); saveKey(p); } });
    on("pv-del", "click", () => removeKey(p));
    on("pv-test", "click", () => testProvider(p));
    if (focusId && byId(focusId)) byId(focusId).focus();
  }
  async function saveKey(p) {
    const inp = byId("pv-key"); const key = inp ? inp.value.trim() : "";
    if (!key) { toast("Paste a key first", true); if (inp) inp.focus(); return; }
    if (!S.online) { toast("The server is offline: keys are stored by the local server only", true); return; }
    inp.value = "";
    try {
      const r = await api("POST", "/pg/keys", { provider: p, key });
      S.config.llm.keys = Object.assign({}, S.config.llm.keys, { [p]: r && r.masked ? r.masked : "stored" });
      renderProviders();
      toast(`${PROVIDERS[p].label} key stored on this machine`);
      const b = byId("pv-test"); if (b) b.focus();
    } catch (e) { toast("Key not stored: " + e.message, true); }
  }
  async function removeKey(p) {
    if (!S.online) return;
    try {
      await api("DELETE", "/pg/keys/" + encodeURIComponent(p));
      S.config.llm.keys = Object.assign({}, S.config.llm.keys, { [p]: null });
      renderProviders();
      toast(`${PROVIDERS[p].label} key removed`);
      const b = byId("pv-key"); if (b) b.focus();
    } catch (e) { toast("Key not removed: " + e.message, true); }
  }
  async function testProvider(p) {
    const box = byId("prov-edit"); if (!box) return;
    let res = box.querySelector(".testres");
    if (!res) { res = document.createElement("p"); box.appendChild(res); }
    res.className = "testres"; res.dataset.p = p; res.setAttribute("role", "status"); res.textContent = "Testing…";
    if (!S.online) { res.className = "testres bad"; res.textContent = "Server offline: start playground/server.py first."; return; }
    const btn = byId("pv-test"); if (btn) btn.disabled = true;
    const c = draftOf().llm || {};
    try {
      const body = { provider: p };
      if (c.models && c.models[p]) body.model = c.models[p];
      if (p === "local" && c.base_url) body.base_url = c.base_url;
      const r = await api("POST", "/pg/llm/test", body);
      if (r && (r.simulated || r.mock)) { res.className = "testres demo"; res.textContent = "Demo: no call made." + (r.ok ? " A key is stored; a live server would call the provider now." : " " + (r.error || "not ready")); }
      else if (r && r.ok) { res.className = "testres ok"; res.textContent = `Connected: ${r.model || "the model"} answered in ${r.latency_ms != null ? Math.round(r.latency_ms) + " ms" : "?"}${r.model_listed === false ? " (the model name was not in the provider's list)" : ""}.`; }
      else { res.className = "testres bad"; res.textContent = "Failed: " + ((r && r.error) || "no answer"); }
    } catch (e) { res.className = "testres bad"; res.textContent = "Failed: " + e.message; }
    if (btn) btn.disabled = false;
  }
  async function loadSkill() {
    const pre = byId("skill-text"); if (!pre || S.skill) return;
    try {
      const r = await api("GET", "/pg/skill");
      S.skill = r;
      pre.textContent = r.text;
      setText("skill-path", r.path);
    } catch (e) { pre.textContent = "The SKILL.md is served by the local server, which is not answering (" + e.message + ")."; }
  }

  /* ---------------- sites: the URL bar and the list ---------------- */
  function saveUrls() { store.set("urls", JSON.stringify(S.urls)); }
  function urlHosts() { return Array.from(new Set(S.urls.map(hostOf))); }
  function renderSites() {
    const box = byId("sitelist");
    const hosts = urlHosts();
    setText("sites-count", String(hosts.length));
    const rb = byId("btn-run"); if (rb) rb.dataset.ready = S.urls.length ? "1" : "";
    setText("urls-sum", S.urls.length ? `${S.urls.length} URL${S.urls.length > 1 ? "s" : ""} on ${hosts.length} site${hosts.length > 1 ? "s" : ""}` : "No URLs yet");
    if (!box) return;
    if (!S.urls.length) {
      box.innerHTML = `<p class="empty-line">No URLs yet. Paste product, listing or article URLs above (one per line), or load the examples.</p>`;
      return;
    }
    const groups = {};
    S.urls.forEach((u) => { const h = hostOf(u); (groups[h] = groups[h] || []).push(u); });
    box.innerHTML = Object.keys(groups).map((h) => {
      const site = siteList().find((s) => s.host === h);
      return `<section class="sgroup"><header>${site ? siteMark(site, 11) : ICON("globe", "ico-s")}<span class="h" title="${esc(h)}">${esc(h)}</span><span class="cnt">${groups[h].length}</span>
        <button type="button" class="btn small" data-run-host="${esc(h)}">Run site<span class="sr"> ${esc(h)}</span></button>
        <button type="button" class="xbtn" data-del-host="${esc(h)}" title="Remove this site">${ICON("close")}<span class="sr">Remove ${esc(h)}</span></button></header>
        <ul>${groups[h].map((u) => `<li><span class="u" title="${esc(u)}">${esc(pathOf(u))}</span>
          <button type="button" class="btn small ghost" data-parse-url="${esc(u)}">Parse once<span class="sr"> ${esc(u)}</span></button>
          <button type="button" class="xbtn" data-run-url="${esc(u)}" title="Run this URL through the autoparser">${ICON("play")}<span class="sr">Run ${esc(u)}</span></button>
          <button type="button" class="xbtn" data-del-url="${esc(u)}" title="Remove this URL">${ICON("close")}<span class="sr">Remove ${esc(u)}</span></button></li>`).join("")}</ul></section>`;
    }).join("");
  }
  function parseUrlText(text) {
    const parts = String(text || "").split(/[\s,]+/).map((x) => x.trim()).filter(Boolean);
    const ok = [], bad = [];
    parts.forEach((u0) => {
      let u = u0;
      if (!/^https?:\/\//i.test(u)) u = "https://" + u;
      try { const x = new URL(u); if (!x.hostname || !x.hostname.includes(".") || /\s/.test(u0)) throw 0; ok.push(x.href); } catch (_) { bad.push(u0); }
    });
    return { ok, bad };
  }
  function addUrls(text) {
    const { ok, bad } = parseUrlText(text);
    let added = 0;
    ok.forEach((u) => { if (!S.urls.includes(u)) { S.urls.push(u); added++; } });
    saveUrls(); renderSites();
    const tg = byId("ub-toggle"); if (added && tg && tg.getAttribute("aria-expanded") !== "true") tg.click();
    const parts = [];
    if (added) parts.push(`${added} added`);
    if (ok.length - added > 0) parts.push(`${ok.length - added} already in the list`);
    if (bad.length) parts.push(`${bad.length} skipped: not a web address (${clip(bad.slice(0, 2).join(", "), 40)}); a URL needs a host with a dot, like shop.example.com`);
    setText("add-note", parts.join(" · ") || "Paste at least one URL");
    const an = byId("add-note"); if (an) an.classList.toggle("bad", !!bad.length && !added);
    return added;
  }
  const EXAMPLES = ["https://homeware.example/p/1001", "https://homeware.example/p/1004", "https://jewelry.example/item/1001",
    "https://jewelry.example/item/1002", "https://rentals.example/homes/1001", "https://rentals.example/homes/1002"];
  function bindSites() {
    on("btn-add", "click", () => { const inp = byId("urls-in"); if (inp && addUrls(inp.value)) inp.value = ""; });
    on("btn-parse-now", "click", () => {
      const inp = byId("urls-in");
      const { ok, bad } = parseUrlText(inp ? inp.value : "");
      if (ok.length) { addUrls(ok[0]); if (inp) inp.value = ok.slice(1).join("\n"); parseOne(ok[0]); return; }
      if (bad.length) { setText("add-note", `Not a web address: ${clip(bad[0], 40)}. A URL needs a host with a dot, like shop.example.com`); const an = byId("add-note"); if (an) an.classList.add("bad"); return; }
      if (S.urls.length) { parseOne(S.urls[0]); return; }
      toast("Paste a URL first", true); if (inp) inp.focus();
    });
    on("urls-in", "keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); byId("btn-add").click(); } });
    on("btn-examples", "click", () => {
      const pub = $$("[data-example-urls]").map((b) => b.dataset.exampleUrls.split(" ")).flat().filter(Boolean);
      addUrls((pub.length ? pub : EXAMPLES).join("\n"));
    });
    on("pub-examples", "click", (e) => {  // the public demo's one-click examples (server.py --public adds them)
      const b = e.target.closest("[data-example-urls]"); if (!b) return;
      const urls = b.dataset.exampleUrls.split(" ").filter(Boolean);
      addUrls(urls.join("\n"));
      startRun(urls, b.dataset.exampleType || "auto");
    });
    on("btn-clear-urls", "click", () => { if (!S.urls.length) return; S.urls = []; saveUrls(); renderSites(); setText("add-note", "List cleared"); });
    on("sitelist", "click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      if (b.dataset.delUrl) { S.urls = S.urls.filter((u) => u !== b.dataset.delUrl); saveUrls(); renderSites(); }
      else if (b.dataset.delHost) { S.urls = S.urls.filter((u) => hostOf(u) !== b.dataset.delHost); saveUrls(); renderSites(); }
      else if (b.dataset.parseUrl) parseOne(b.dataset.parseUrl);
      else if (b.dataset.runUrl) startRun([b.dataset.runUrl]);
      else if (b.dataset.runHost) startRun(S.urls.filter((u) => hostOf(u) === b.dataset.runHost));
    });
    on("run-type", "change", (e) => {
      const v = e.target.value;
      if (S.public) { S.pubType = v; return; }  // the public demo: the type goes with each run, the config stays locked
      if (v === "auto") { if (!S.config.router.enabled) patchConfig({ router: { enabled: true }, models: { router: true } }); }
      else { S.manualType = v; store.set("type", v); if (S.config.router.enabled) patchConfig({ router: { enabled: false }, models: { router: false } }); else applyConfig(); }
    });
  }

  /* ---------------- run, stop, reset, the demo ---------------- */
  function syncRunButtons() {
    const rb = byId("btn-run"); if (rb) rb.disabled = S.running || S.demo;
    const sb = byId("btn-stop"); if (sb) sb.disabled = !S.running;
    const db = byId("btn-demo"); if (db) { db.setAttribute("aria-pressed", String(S.demo)); const t = db.querySelector(".btn-t"); if (t) t.textContent = S.demo ? "Stop demo" : "Demo"; }
    const nd = byId("now-dot"); if (nd) nd.classList.toggle("live", !!(S.running || (S.demo && !S.paused)));
    document.documentElement.classList.toggle("is-demo", !!S.demo);
    document.documentElement.classList.toggle("is-running", !!S.running);
    const bar = byId("replaybar"); if (bar) bar.hidden = !S.demo;
    refreshPill();
  }
  async function startRun(urls, typeOverride) {
    if (S.demo) stopDemo(true);
    if (!S.online) { toast("The local server is offline. Press Demo for an example run.", true); return; }
    urls = (urls || []).filter(Boolean);
    if (!urls.length && !S.mock) { const inp = byId("urls-in"); if (inp) inp.focus(); toast("Add at least one URL first", true); return; }
    const rep = byId("run-repeat");
    const pageType = S.public ? (typeOverride || S.pubType || "auto") : (S.config.router.enabled ? "auto" : (S.manualType || "auto"));
    const body = { urls, page_type: pageType, repeat: Math.max(1, Math.min(num(rep && rep.max, 50), Math.round(num(rep && rep.value, 1)))) };
    if (S.mock) body.speed = S.speed;
    Viz().speed = S.mock ? S.speed : 1;
    resetView(); clearLog();
    S.demoDone = false;
    S.recorded = []; S.recording = true; // from now: the run's first events can arrive before the server's answer
    try {
      const rb = byId("btn-run"); if (rb) rb.disabled = true;
      const r = await api("POST", "/pg/run", body);
      S.running = true; S.lastEventAt = Date.now();
      syncRunButtons();
      setNow(r && r.mock ? `Mock server: it plays its example run (${r.requests || 42} requests on three made-up shops); your URLs are not fetched in mock mode.`
        : r && r.queued ? `Your run (${r.requests} request${r.requests === 1 ? "" : "s"}) waits in the queue: ${r.ahead} ahead of it.`
        : `Run started: ${r && r.requests ? r.requests : urls.length * body.repeat} requests`);
      pollState(false);
    } catch (e) { S.recording = false; toast("Run not started: " + e.message, true); syncRunButtons(); }
  }
  async function stopRun() {
    if (S.demo) { stopDemo(); return; }
    try { await api("POST", "/pg/run/stop"); toast("Run stopped"); } catch (e) { toast("Stop failed: " + e.message, true); }
    S.running = false; S.recording = false; syncRunButtons(); pollState(true);
  }
  /* one page, synchronous (POST /pg/parse); its answer is replayed on the view as one Laya request */
  async function parseOne(url) {
    if (S.public) { startRun([url]); return; }  // the public demo: one page is a one-page run (it joins the queue)
    if (S.demo) stopDemo(true);
    if (S.demoDone) S.demoDone = false;
    if (!S.online) { toast("The local server is offline. Press Demo for an example run.", true); return; }
    setNow("Parsing one page: " + clip(url, 70));
    let r;
    try { r = await api("POST", "/pg/parse", { url, page_type: S.config.router.enabled ? "auto" : (S.manualType || "auto") }); }
    catch (e) { toast("Parse failed: " + e.message, true); setNow("Parse failed: " + e.message); return; }
    resetView();
    const key = r.key || hostOf(url) + "|" + (r.page_type || "") + "|/*";
    const rid = r.request_id || "parse-" + Date.now();
    const shownUrl = r.url || url;
    const tm = r.timings_ms || {};
    const fields = Array.isArray(r.fields) ? r.fields.filter((f) => f && typeof f === "object") : [];
    const evs = [{ type: "request.start", data: { url: shownUrl, host: hostOf(shownUrl), page_type: "auto" } }, { type: "fetch.done", data: { ms: tm.fetch } }];
    if (r.router && r.router.used) evs.push({ type: "router.scores", data: { used: true, scores: r.router.scores || {}, pick: r.router.pick, page_type: r.page_type } });
    evs.push({ type: "model.options", data: { model: r.page_type, fields: fields.map((f) => ({ name: f.name, options: f.options || [] })) } });
    evs.push({ type: "model.pick", data: { model: r.page_type, fields } });
    evs.push({ type: "result", data: { url: shownUrl, route: r.route === "none" ? "laya" : (r.route || "laya"), page_type: r.page_type, fields, timings_ms: tm, parse: true } });
    let i = 0;
    const step = () => {
      if (i >= evs.length) {
        Viz().done(rid);
        if (r.mock || r.simulated) {
          const lbl = hostOf(shownUrl) !== hostOf(url)
            ? `Example answer: the mock server answers with a stored example (${hostOf(shownUrl)}), not your URL.`
            : `Example answer from the mock server (${hostOf(shownUrl)}).`;
          if (S.last.result) S.last.result.recorded = lbl;
          renderResult(); setNow(lbl);
        } else if (r.route === "none") { setNow("No model read this page: " + ((r.notes || [])[1] || "its page type is switched off")); }
        return;
      }
      const ev = evs[i++];
      ingest(Object.assign({ t: Date.now() / 1000, run_id: "parse", request_id: rid, key }, ev));
      setTimeout(step, REDUCED.matches ? 0 : 380);
    };
    step();
  }
  function resetView() {
    S.sites = {}; S.siteOrder = [];
    S.counters = { requests: 0, laya: 0, parser: 0, saved_pct: 0, jobs: 0, cost_usd: 0 };
    S.cur = {};
    S.last = { rid: null, url: null, host: null, key: null, result: null, scores: null, win: null, options: null, pick: null, fetch: null };
    S.writer = { state: "idle", key: null, attempts: [], jobs: [] };
    S.checks = {}; S.shots = []; S.kHist = []; S.layaChecks = []; S.wj = {}; S.checkKey = null;
    Viz().reset();
    renderCounters(); renderSiteCards(); renderLegend(); renderResult(); renderSites();
    refreshTip();
  }
  async function resetAll() {
    if (S.demo) stopDemo(true);
    S.demoDone = false;
    if (S.online && !S.public) { try { await api("POST", "/pg/reset"); } catch (e) { toast("Reset failed: " + e.message, true); return; } }
    S.running = false; S.recording = false;
    resetView(); clearLog();
    const w = byId("welcome"); if (w) w.hidden = false;
    S.seen = false;
    setNow("Reset: parsers, stacks and counters dropped.");
    syncRunButtons();
  }

  /* the in-page demo: plays ui/shared/demo-run.json (three made-up shops), no server, models or keys needed */
  function timed(arr) {
    return arr.map((e, i) => {
      const prev = arr[i - 1];
      const scale = e.t > 1e12 ? 1 : 1000;
      const dt = prev && e.t != null && prev.t != null ? Math.max(0, Math.min(4000, (e.t - prev.t) * scale)) : 250;
      return Object.assign({}, e, { dt });
    });
  }
  function settingsFrom(evs) {
    const st = evs.find((e) => e.type === "run.start");
    const c = st && st.data && st.data.config;
    if (c && c.n_learn) return { n_learn: c.n_learn, k_start: c.k_start, k_ladder: c.k_ladder || [c.k_start] };
    let n = null, k0 = null; const ks = new Set();
    evs.forEach((e) => {
      const d = e.data || {};
      if (e.type === "stack.update" && n == null && d.n_learn) n = d.n_learn;
      if (e.type === "parser.active" && d.k != null) { if (k0 == null) k0 = d.k; ks.add(+d.k); }
      if (e.type === "k.change") { [d.frm, d.from, d.to].forEach((x) => { if (x != null) ks.add(+x); }); }
    });
    const lad = Array.from(ks).filter((x) => !isNaN(x)).sort((a, b) => a - b);
    return { n_learn: n || cfgA().n_learn, k_start: k0 != null ? k0 : (lad[0] || cfgA().k_start), k_ladder: lad.length ? lad : (cfgA().k_ladder || [cfgA().k_start]) };
  }
  async function loadDemo() {
    if (S.demoRun) return S.demoRun;
    const base = (document.querySelector('meta[name="pg-shared"]') || {}).content || "../shared/";
    try {
      const r = await fetch(base + "demo-run.json", { cache: "no-store" });
      if (!r.ok) throw new Error(String(r.status));
      const arr = await r.json();
      if (!Array.isArray(arr) || !arr.length) throw new Error("empty");
      S.demoRun = timed(arr);
    } catch (_) { S.demoRun = null; }
    return S.demoRun;
  }
  async function startDemo(events, label) {
    stopDemo(true);
    S.demoDone = false;
    let evs = events;
    if (!evs) {
      const db = byId("btn-demo"); if (db) db.disabled = true;
      evs = await loadDemo();
      if (db) db.disabled = false;
      if (!evs) { toast("The demo file (ui/shared/demo-run.json) could not be loaded", true); return; }
      label = label || "Demo: an example run on three made-up shops. It shows how the steps work; its values are illustrative, not measured.";
    }
    S.demo = true; S.paused = false; S.shownDemo = true;
    S.demoEvents = evs; S.demoIdx = 0; S.demoClock = 0;
    S.demoTotal = evs.reduce((a, e) => a + num(e.dt, 0), 0) / 1000;
    S.demoSettings = settingsFrom(evs);
    Viz().speed = S.speed;
    resetView(); clearLog();
    applyConfig();
    Viz().setKLabel(`K ${S.demoSettings.k_start} · no parser yet`, null);
    syncRunButtons(); renderReplay();
    setNow(label);
    S.player = setTimeout(demoStep, 250);
  }
  function demoStep() {
    if (!S.demo || S.paused) return;
    const evs = S.demoEvents;
    if (S.demoIdx >= evs.length) {
      S.player = setTimeout(() => { stopDemo(true); S.demoDone = true; refreshPill(); setNow("Demo finished. Hover any step to see what it is, or press Demo to play it again."); }, 900);
      return;
    }
    const ev = evs[S.demoIdx++];
    S.demoClock += num(ev.dt, 0) / 1000;
    ingest(Object.assign({ run_id: "demo" }, ev, { t: Date.now() / 1000 }));
    renderReplay();
    const nx = evs[S.demoIdx];
    S.player = setTimeout(demoStep, nx ? Math.max(0, num(nx.dt, 300)) / S.speed : 0);
  }
  function stopDemo(silent) {
    clearTimeout(S.player); S.player = null;
    if (!S.demo) return;
    S.demo = false; S.paused = false; S.demoSettings = null;
    applyConfig(); syncRunButtons();
    if (!silent) setNow("Demo stopped.");
  }
  function togglePause() {
    if (!S.demo) return;
    S.paused = !S.paused;
    if (S.paused) { clearTimeout(S.player); setNow("Demo paused. Hover any step to see what it is."); }
    else S.player = setTimeout(demoStep, 120);
    renderReplay(); syncRunButtons();
  }
  function setSpeed(v) {
    S.speed = v; store.set("speed", String(v));
    Viz().speed = v;
    renderReplay();
  }
  function renderReplay() {
    const tot = S.demoTotal || 0, at = Math.min(tot, S.demoClock || 0);
    const f = byId("replay-fill"); if (f) f.style.width = (tot ? (100 * at / tot) : 0).toFixed(1) + "%";
    const pr = byId("replay-progress"); if (pr) { pr.setAttribute("aria-valuenow", String(Math.round(at))); pr.setAttribute("aria-valuemax", String(Math.round(tot))); pr.setAttribute("aria-valuetext", `${fmtDur(at)} of ${fmtDur(tot)}`); }
    setText("replay-time", `${fmtDur(at)} / ${fmtDur(tot)}`);
    $$("#demo-speed [data-speed]").forEach((b) => { const v = +b.dataset.speed === +S.speed; b.setAttribute("aria-checked", String(v)); b.tabIndex = v ? 0 : -1; });
    const pb = byId("btn-replay-pause");
    if (pb) { pb.innerHTML = ICON(S.paused ? "play" : "pause") + `<span class="btn-t">${S.paused ? "Resume" : "Pause"}</span>`; pb.setAttribute("aria-pressed", String(!!S.paused)); }
  }
  function replayRecorded() {
    if (!S.recorded.length) { toast("No live run recorded in this page yet", true); return; }
    startDemo(timed(S.recorded), "Replay of the last run in this page.");
  }

  /* ---------------- events ---------------- */
  function norm(raw) {
    const d = raw.data && typeof raw.data === "object" ? raw.data : {};
    const key = raw.key || d.key || d.site || null;
    return { type: raw.type || "", key, rid: raw.request_id || d.request_id || null, data: d, t: raw.t, run: raw.run_id };
  }
  function avgConf(fields) { const c = (fields || []).map((f) => +f.confidence).filter((x) => !isNaN(x) && x !== null); return c.length ? c.reduce((a, b) => a + b, 0) / c.length : null; }
  function normFields(d) {
    if (d && d.data && typeof d.data === "object" && !Array.isArray(d.data)) {
      const cf = d.confidence || {}, sr = d.source || d.sources || {};
      return Object.keys(d.data).map((k) => ({ name: k, value: d.data[k], confidence: typeof cf === "object" ? cf[k] : null, source: typeof sr === "object" ? sr[k] : sr }));
    }
    let f = pick(d, "fields", "result");
    if (f && !Array.isArray(f) && typeof f === "object") {
      if (Array.isArray(f.fields)) f = f.fields;
      else f = Object.keys(f).map((k) => (typeof f[k] === "object" && f[k] !== null && "value" in f[k]) ? Object.assign({ name: k }, f[k]) : { name: k, value: f[k] });
    }
    return Array.isArray(f) ? f : [];
  }
  function normOptions(d) {
    const o = pick(d, "fields", "options");
    if (Array.isArray(o)) return o.map((x) => ({ name: x.name || x.field, options: x.options || x.candidates || [], value: x.value }));
    if (o && typeof o === "object") return Object.keys(o).map((k) => ({ name: k, options: Array.isArray(o[k]) ? o[k] : (o[k].options || []) }));
    return [];
  }
  function argmax(sc) { let b = null, bv = -1; for (const k in sc) if (+sc[k] > bv) { bv = +sc[k]; b = k; } return b; }
  function kBadge(site, pulse) {
    const K = num(site.k, 0); if (!K) return;
    Viz().setK(K, pulse, Math.max(1, K - num(site.since, 0)), site);
  }
  function writerNode(text) {
    const working = Object.values(S.wj).filter((j) => j.state === "working");
    Viz().writer(working.length > 0, text || (working.length > 1 ? `${working.length} jobs writing…` : working.length === 1 ? "writing…" : null));
  }
  let renderTimer = 0;
  function scheduleRender() {
    if (renderTimer) return;
    renderTimer = setTimeout(() => { renderTimer = 0; renderCounters(); renderSiteCards(); renderLegend(); renderSites(); refreshTip(); }, 140);
  }
  const fmtCost = (v) => "$" + num(v, 0).toFixed(2);

  function ingest(raw) {
    const e = norm(raw);
    if (!S.seen) { S.seen = true; const w = byId("welcome"); if (w) w.hidden = true; }
    const d = e.data;
    S.lastEventAt = Date.now();
    const local = S.demo || !S.online || raw.run_id === "parse";
    const C = S.counters;
    if (/^run\.(done|end|stopped|stop)$/.test(e.type)) {
      if (local) {
        if (d.requests != null) C.requests = d.requests; if (d.laya != null) C.laya = d.laya; if (d.parser != null) C.parser = d.parser; if (d.saved_pct != null) C.saved_pct = d.saved_pct;
        renderCounters();
      } else { S.running = false; S.recording = false; syncRunButtons(); pollState(true); }
      const m = e.type === "run.stopped" ? "Run stopped" : `Run finished${d.requests != null ? `: ${d.requests} requests, ${d.laya} read by Laya, ${d.parser} by a parser, ${Math.round(d.saved_pct || 0)}% of Laya calls saved` : ""}`;
      setNow(m, e.type); logLine(e, m, null); Viz().event(Object.assign({ site: null }, e));
      return;
    }
    if (e.type === "run.reset") { if (!S.demo && raw.run_id !== "demo" && d.why !== "new replay") { resetView(); setNow("Reset: parsers, stacks and counters dropped."); } return; }
    if (e.type === "run.start") {
      const n = d.requests || (d.urls ? d.urls.length : null);
      const m = `Run started${n ? `: ${n} requests on ${(d.sites || []).length || "?"} sites` : ""}`;
      setNow(m, e.type); logLine(e, m, null); Viz().event(Object.assign({ site: null }, e));
      return;
    }
    if (!S.demo && !S.running && e.type === "request.start" && raw.run_id !== "parse") { S.running = true; syncRunButtons(); pollState(false); }
    const host0 = d.host || (d.url ? hostOf(d.url) : null);
    // a request that starts without a key (live, auto: minimal picks the key later) belongs to its host's only site, if
    // it has one; with several (page types, templates) the key that comes with its later events decides
    const hostSites = host0 && !e.key && e.type === "request.start" ? siteList().filter((s) => s.host === host0) : [];
    const site = e.key ? ensureSite(e.key, host0) : (hostSites.length === 1 ? hostSites[0] : null);
    const host = site ? site.host : (host0 || "");
    const rid = e.rid || (e.key ? "k:" + e.key : "x");
    let msg = "";
    switch (e.type) {
      case "request.start": {
        if (local) C.requests++;
        const url = d.url || (site && site.host ? "https://" + site.host + "/" : "");
        S.cur[rid] = { url, host, key: e.key, n: d.n };
        S.last.rid = rid; S.last.url = url; S.last.host = host; S.last.key = e.key;
        if (site) { site.state = site.parser_version ? (site.state === "repairing" ? "repairing" : "serving") : (site.state === "building" ? "building" : "learning"); if (url && !site.urls.includes(url)) site.urls = site.urls.concat(url).slice(-30); site.req_n = d.n || site.req_n; }
        Viz().setSub("url", clip(host, 22));
        Viz().go(rid, ["url", "fetch"], site, "req");
        msg = `${host}: request ${d.n || ""} starts, ${clip(pathOf(url), 48)}`;
        break;
      }
      case "fetch.done": {
        S.last.fetch = d;
        const ms = pick(d, "ms", "elapsed_ms", "fetch_ms");
        const kb = d.bytes ? Math.round(d.bytes / 1024) + " kB" : "";
        Viz().setSub("fetch", [kb, ms != null ? Math.round(ms) + " ms" : ""].filter(Boolean).join(" · ") || "done");
        msg = `${host}: page fetched${kb ? " (" + kb + (ms != null ? ", " + Math.round(ms) + " ms" : "") + ")" : ""}`;
        break;
      }
      case "router.scores": {
        const sc = scoresToModels(pick(d, "scores") || (d.router && d.router.scores) || {});
        const win = modelIdOf(pick(d, "page_type", "pick", "picked", "winner") || argmax(sc));
        S.last.scores = sc; S.last.win = win;
        if (site && win) site.page_type = win;
        const how = d.chosen_by ? (KEY_HOW[d.chosen_by] || d.chosen_by) : "";
        if (d.used === false && d.chosen_by) { Viz().setScores({}, win); Viz().setSub("router", `${shortName(win)} · ${KEY_SHORT[d.chosen_by] || d.chosen_by}`); }
        else if (d.used === false) { Viz().setSub("router", "off: " + shortName(win)); }
        else { Viz().setScores(sc, win); Viz().setSub("router", `${shortName(win)} ${sc[win] != null ? (+sc[win]).toFixed(2) : ""}`.trim()); }
        Viz().go(rid, ["fetch", "router"], site, "req");
        const tpl = d.template > 1 ? ` (template ${d.template})` : "";
        msg = d.used === false && d.chosen_by ? `Key: ${modelName(win)}${tpl}, from ${how}; the router was not needed`
          : d.used === false ? `Router off: the page goes to ${modelName(win)}`
          : `Router: ${modelName(win)}${sc[win] != null ? " (" + (+sc[win]).toFixed(2) + ")" : ""}${d.chosen_by ? tpl : ""}`;
        break;
      }
      case "model.options": {
        const ops = normOptions(d);
        const pt = modelIdOf(pick(d, "model", "page_type") || S.last.win);
        S.last.options = { page_type: pt, fields: ops, rid, host };
        const nopt = ops.reduce((a, f) => a + (f.options ? f.options.length : 0), 0);
        Viz().setSub("pick", `${nopt} options`);
        if (pt) Viz().go(rid, ["router", "m:" + pt], site, "req");
        msg = `Laya (${modelName(pt)}) weighs ${nopt} options for ${ops.length} fields`;
        break;
      }
      case "model.pick": {
        const fields = normFields(d);
        const pt = modelIdOf(pick(d, "model", "page_type") || S.last.win);
        S.last.pick = { page_type: pt, fields, rid, host };
        if (!S.last.options || S.last.options.rid !== rid) S.last.options = { page_type: pt, fields: fields.map((f) => ({ name: f.name, options: f.options || [], value: f.value })), rid, host };
        const a = avgConf(fields);
        Viz().setSub("pick", `${fields.filter((f) => f.value != null).length}/${fields.length} fields${a != null ? " · " + a.toFixed(2) : ""}`);
        if (pt) Viz().go(rid, ["router", "m:" + pt, "pick"], site, "req");
        msg = (d.check || (site && site.parser_version)) ? `Laya re-reads ${host} to check the parser` : `Laya picked ${fields.filter((f) => f.value != null).length} of ${fields.length} fields${a != null ? ", average confidence " + a.toFixed(2) : ""}`;
        break;
      }
      case "result": {
        const route = pick(d, "route") || "laya";
        const fields = normFields(d);
        const tm = d.timings_ms || (d.ms && typeof d.ms === "object" ? d.ms : {});
        const url = d.url || (S.cur[rid] && S.cur[rid].url) || S.last.url;
        S.last.result = { rid, url, host, key: e.key, route, page_type: d.page_type || (site && site.page_type), fields, timings_ms: tm, raw, state: d.state,
          res: d.chosen_by ? { key: d.key || e.key, template: d.template, chosen_by: d.chosen_by, similarity: d.similarity, router: d.router, mismatch: d.mismatch, guard: d.guard } : null };
        if (local) { if (route === "laya" || route === "both") C.laya++; if (route === "parser" || route === "both") C.parser++; }
        if (site) { if (route === "laya" || route === "both") site.laya_n++; if (route === "parser" || route === "both") site.parser_n++; if (d.page_type) site.page_type = d.page_type; if (url && !site.urls.includes(url)) site.urls = site.urls.concat(url).slice(-30); }
        if (typeof d.ms === "number" && !Object.keys(tm).length) S.last.result.timings_ms = { [route === "both" ? "total" : route]: d.ms };
        if (site && d.state) site.state = normState(d.state);
        if (site && d.k != null && route !== "laya") site.k = d.k;
        const ms = typeof d.ms === "number" ? d.ms : route === "parser" ? tm.parser : (tm.laya != null ? tm.laya : tm.total);
        Viz().setSub("result", ({ laya: "Laya", parser: "Parser", both: "Checked" }[route] || route) + (ms != null ? " · " + Math.round(ms) + " ms" : ""));
        if (site && route === "parser") site.since = (site.since || 0) + 1;
        if (site && route === "both") site.since = 0;
        if (site && site.parser_version && (route === "parser" || route === "both")) kBadge(site, false);
        if (route === "parser") { Viz().go(rid, ["router", "parser", "result"], site, "req"); Viz().done(rid); }
        else if (route === "both") { Viz().go(rid, ["pick", "result"], site, "req"); Viz().done(rid); }
        else Viz().go(rid, ["pick", "result"], site, "req");
        renderResult();
        msg = `${host}: answered by ${ROUTE_LABEL[route] || route}${ms != null ? " in " + Math.round(ms) + " ms" : ""}`;
        break;
      }
      case "stack.update": {
        const n = num(pick(d, "n", "size", "count"), site ? site.n : 0);
        const N = num(pick(d, "n_learn", "N", "of"), cfgA().n_learn);
        if (site) { site.n = n; site.n_learn = N; if (d.state) site.state = normState(d.state); }
        Viz().go(rid, ["result", "stack"], site, "req");
        Viz().done(rid);
        Viz().setStack(site, n, N);
        msg = `${host}: ${n} sample${n === 1 ? "" : "s"} stacked${n === N ? ", the writer can start" : n > N ? ` (the writer started at ${N})` : ` of ${N}`}`;
        break;
      }
      case "writer.start": {
        if (local) C.jobs++;
        const prov = pick(d, "provider") || (S.config.llm && S.config.llm.provider);
        const job = { state: "working", key: e.key, host, attempts: [], version: d.version || null, provider: prov, model: d.model, reason: d.reason, samples: d.samples };
        S.wj[e.key] = job;
        S.writer = Object.assign({}, S.writer, { state: "working", key: e.key, host, provider: prov, model: d.model, attempts: job.attempts });
        if (site) site.state = (d.reason === "repair" || site.parser_version) ? "repairing" : "building";
        Viz().go("w:" + e.key, d.reason !== "repair" ? ["stack", "writer"] : ["writer"], site, d.reason === "repair" ? "repair" : "bundle");
        writerNode();
        S.checks[e.key] = {}; S.shots = S.shots.filter((s) => s.key !== e.key);
        if (S.checkKey === e.key || !S.checkKey) ["samples", "shots", "backend", "laya2"].forEach((k) => Viz().checkChip(k, null, ""));
        const pl = S.public ? "the open model" : (PROVIDERS[prov] || { label: prov || "the writer" }).label;
        msg = `${host}: ${pl}${d.model ? " (" + d.model + ")" : ""} ${d.reason === "repair" ? "repairs" : "writes"} a parser from ${d.samples || (site && site.n) || "the"} samples`;
        break;
      }
      case "writer.attempt": {
        const job = S.wj[e.key] || (S.wj[e.key] = { state: "working", key: e.key, host, attempts: [] });
        const why = Array.isArray(d.why) ? d.why.join("; ") : d.why;
        const note = why || d.note || d.error || (d.agreement != null ? `agreement ${(d.agreement * 100).toFixed(1)}% on ${d.checked || "?"} values` : "");
        const at = { attempt: pick(d, "attempt", "n") || job.attempts.length + 1, ok: d.ok, note, cost: d.cost_usd };
        job.attempts.push(at);
        writerNode(`attempt ${at.attempt}${at.ok === false ? ": fails" : at.ok ? ": passes" : ""}`);
        msg = `${host}: writer attempt ${at.attempt}${at.ok === false ? " fails" : at.ok ? " passes" : ""}${note ? ", " + note : ""}`;
        break;
      }
      case "writer.done": {
        const ok = d.ok !== false;
        const cost = num(pick(d, "cost_usd", "cost"), 0);
        if (local) C.cost_usd = +(num(C.cost_usd, 0) + cost).toFixed(4);
        const job = S.wj[e.key] || { attempts: [] };
        job.state = ok ? "done" : "failed"; job.version = d.version; job.cost = cost; job.secs = d.secs; job.agreement = d.agreement;
        S.writer.jobs = (S.writer.jobs || []).concat({ host, version: d.version, attempts: d.attempts || job.attempts.length, cost, ok, secs: d.secs }).slice(-12);
        writerNode(ok ? `v${d.version || "?"} · ${fmtCost(cost)}` : "failed");
        Viz().setState("writer", "err", !ok);
        if (ok) Viz().go("w:" + e.key, ["writer", "checks"], site, "bundle"); else Viz().done("w:" + e.key);
        msg = ok ? `${host}: parser v${d.version || "?"} written in ${d.attempts || job.attempts.length || 1} attempt${(d.attempts || 1) > 1 ? "s" : ""}${d.secs ? ", " + d.secs + " s" : ""}, ${fmtCost(cost)}` : `${host}: the writer failed${d.error ? ": " + d.error : ""}`;
        break;
      }
      case "check.result": {
        let k = String(pick(d, "check", "kind", "name", "method") || "samples").toLowerCase();
        if (/shot|screen|visual/.test(k)) k = "shots"; else if (/backend|endpoint|api/.test(k)) k = "backend"; else if (/laya/.test(k)) k = "laya2"; else k = "samples";
        const ok = d.ok === null ? null : d.ok !== undefined ? !!d.ok : d.pass !== undefined ? !!d.pass : true;
        let detail;
        if (d.passed != null && d.total != null) detail = `${d.passed}/${d.total}`;
        else if (k === "shots" && d.judged != null) detail = `${d.ok_fields != null ? d.ok_fields : "?"}/${d.judged}`;
        else if (k === "samples" && d.agreement != null) detail = `${(d.agreement * 100).toFixed(1)}%`;
        else detail = ok === null ? "not run" : ok ? "pass" : "fail";
        let note = d.detail || d.note || "";
        if (!note && k === "samples" && d.n != null) note = `${d.n} samples compared, ${d.conflicts || 0} conflicts`;
        if (!note && k === "shots" && d.pages != null) note = `${d.pages} pages judged, ${d.wrong || 0} wrong, ${d.missing || 0} missing`;
        (S.checks[e.key] = S.checks[e.key] || {})[k] = { ok, detail, note, raw: d };
        S.checkKey = e.key;
        Viz().checkChip(k, ok === null ? "na" : ok ? "ok" : "bad", detail);
        msg = `${host}: check on ${CHECK_LABEL[k].toLowerCase()} ${ok === null ? "not run" : ok ? "passes" : "fails"} (${detail})${note ? ", " + note : ""}`;
        break;
      }
      case "shot.ready": {
        const outlined = d.outlined || (d.boxes || []).map((b) => b.field || b.name);
        S.shots = S.shots.concat({ url: d.url, boxes: d.boxes || [], outlined, page: d.page || d.letter, page_url: d.page_url, host, key: e.key }).slice(-9);
        S.checkKey = e.key;
        const n = S.shots.filter((s) => s.key === e.key).length;
        Viz().checkChip("shots", "run", `${n} shot${n > 1 ? "s" : ""}`);
        msg = `${host}: screenshot ${d.letter || d.page || n} taken, ${outlined.length} fields outlined`;
        break;
      }
      case "parser.active": {
        const v = pick(d, "version", "parser_version") || 1;
        if (site) site.since = 0;
        if (S.wj[e.key]) S.wj[e.key].state = "live";
        if (site) { site.parser_version = v; site.state = "serving"; site.k = d.k != null ? d.k : (site.k || (S.demoSettings ? S.demoSettings.k_start : cfgA().k_start)); site.sources = d.sources || site.sources; site.fields = d.fields || site.fields; }
        if (site) kBadge(site, true);
        writerNode();
        Viz().go("w:" + e.key, ["checks", "parser"], site, "bundle");
        Viz().done("w:" + e.key);
        Viz().setState("parser", "serving", true);
        Viz().setState("parser", "warn", false);
        const live = siteList().filter((s) => s.parser_version);
        Viz().setSub("parser", `v${v} · ${live.length} site${live.length > 1 ? "s" : ""}`);
        Viz().parserSites(live);
        msg = `${host}: parser v${v} serves from now on`;
        break;
      }
      case "laya.check": {
        const agree = d.agree !== undefined ? !!d.agree : d.ok !== undefined ? !!d.ok : Array.isArray(d.bad) ? d.bad.length === 0 : true;
        const ov = pick(d, "overlap", "score");
        S.layaChecks = S.layaChecks.concat({ host, agree, overlap: ov, k: d.k, bad: d.bad || [], per_field: d.per_field || null, key: e.key }).slice(-20);
        Viz().go("k:" + rid, ["parser", "pick"], site, agree ? "check" : "repair"); Viz().done("k:" + rid);
        if (site && ov != null) site.overlap = site.overlap.concat(+ov).slice(-40);
        Viz().flash("pick");
        Viz().setState("parser", "warn", !agree);
        msg = `Laya re-check on ${host}: ${agree ? "agrees" : "disagrees"}${ov != null ? " (overlap " + (+ov).toFixed(2) + ")" : ""}`;
        break;
      }
      case "k.change": {
        const to = pick(d, "to", "k", "new"), from = pick(d, "frm", "from", "old"), why = d.why || d.reason || "";
        if (site) site.k = to;
        const down = from != null && to != null && +to < +from;
        S.kHist = S.kHist.concat({ host, from, to, reason: why, down }).slice(-20);
        if (site) { site.since = 0; kBadge(site, true); } else Viz().setK(to, true, null, null);
        msg = `${host}: K ${from != null ? from + " → " : ""}${to}${why ? " (" + why + ")" : ""}`;
        break;
      }
      case "repair.start": {
        if (site) site.state = "repairing";
        Viz().setState("parser", "warn", true);
        Viz().go("w:" + e.key, ["parser", "checks", "writer"], site, "repair");
        const bad = Array.isArray(d.bad) && d.bad.length ? d.bad.map(label).join(", ") : "";
        msg = `${host}: repair starts${d.reason ? ", " + d.reason : ""}${bad ? ", fields off: " + bad : ""}${d.overlap != null ? " (overlap " + (+d.overlap).toFixed(2) + ")" : ""}`;
        break;
      }
      case "error": {
        const m = (d.stage ? d.stage + ": " : "") + (pick(d, "message", "error", "detail") || "error");
        Viz().setState("result", "err", true);
        setTimeout(() => Viz().setState("result", "err", false), 1500);
        if (rid) Viz().done(rid);
        msg = `Error${host ? " on " + host : ""}: ${m}`;
        if (!S.demo) toast(msg, true);
        break;
      }
      case "state.change": msg = `${host}: ${d.frm || "?"} → ${d.to || "?"}${d.why ? " (" + d.why + ")" : ""}`; if (site && d.to) site.state = normState(d.to); break;
      case "writer.call.start": msg = `${host}: the writer calls ${d.provider || "the provider"}${d.model ? " (" + d.model + ")" : ""}${d.phase ? ", " + d.phase : ""}`; break;
      case "writer.call": msg = `${host}: the writer's call took ${d.secs != null ? d.secs + " s" : "?"}${d.cost_usd != null ? ", " + fmtCost(d.cost_usd) : ""}`; break;
      case "model.loading": msg = `Loading the ${modelName(d.model)} model…`; break;
      case "model.loaded": msg = `${modelName(d.model)} model loaded${d.load_s != null ? " in " + d.load_s + " s" : ""}`; break;
      case "model.unloaded": msg = `${modelName(d.model)} model unloaded (memory)`; break;
      case "parser.rollback": msg = `${host}: parser rolled back to v${d.version || "?"}`; break;
      case "route": msg = `${host}: route ${d.route || "?"}${d.k != null ? ", K " + d.k : ""}`; break;
      case "mismatch": msg = `${host}: the page looks like ${modelName(d.looks_like) || "none of the types"} (by ${d.by || "?"}${d.score != null ? ", " + (+d.score).toFixed(2) : ""}), not ${modelName(d.given)}: Laya answers, the page goes on no stack`; break;
      case "guard": msg = `${host}: outside the parser's template${d.similarity != null ? ` (structure ${(+d.similarity).toFixed(2)}, needs ${d.threshold != null ? (+d.threshold).toFixed(2) : "?"})` : ""}: Laya answers`; break;
      case "key.new": msg = `New key ${e.key || ""}${d.template > 1 ? ` (template ${d.template})` : ""}${d.type_source ? `, its type from ${KEY_HOW[d.type_source] || d.type_source}` : ""}`; break;
      case "key.split": msg = `Key ${e.key || ""} split: ${d.pages || "some"} pages of another structure move to ${d.new_key || "a new key"}`; break;
      case "sample.skipped": msg = `${host}: answered by Laya, not learned (${d.reason || "not sure enough"})`; break;
      default: msg = label(e.type);
    }
    if (local) C.saved_pct = C.requests ? Math.round(1000 * (C.requests - C.laya) / C.requests) / 10 : 0;
    setNow(msg, e.type, site);
    logLine(e, msg, site);
    Viz().event(Object.assign({ site }, e));
    scheduleRender();
  }

  /* ---------------- panels ---------------- */
  function renderCounters() {
    const C = S.counters;
    setText("c-requests", String(num(C.requests, 0)));
    setText("c-laya", String(num(C.laya, 0)));
    setText("c-parser", String(num(C.parser, 0)));
    setText("c-saved", Math.round(num(C.saved_pct, 0)) + "%");
    setText("c-jobs", String(num(C.jobs, 0)));
    setText("c-cost", fmtCost(C.cost_usd));
    const bar = byId("c-saved-bar"); if (bar) bar.style.width = Math.max(0, Math.min(100, num(C.saved_pct, 0))) + "%";
  }
  function renderLegend() {
    const L = byId("legend"); if (!L) return;
    const list = siteList();
    if (!list.length) { L.innerHTML = `<span class="muted">No sites yet</span>`; return; }
    // one host can have several keys (page types, templates: |t2 ...): then each says which
    const dup = {}; list.forEach((s) => { dup[s.host] = (dup[s.host] || 0) + 1; });
    const which = (s) => { if (dup[s.host] < 2) return ""; const p = String(s.key).split("|"); const t = /^t\d+$/.test(p[p.length - 1]) ? " " + p[p.length - 1] : ""; return ` · ${shortName(s.page_type || p[1])}${t}`; };
    L.innerHTML = list.slice(0, 6).map((s) => `<span class="site" data-tip="site" data-key="${esc(s.key)}">${siteMark(s, 10)}<span class="h">${esc(clip(s.host, 26))}${esc(which(s))}</span><span class="st">${esc(STATE_LABEL[s.state] || s.state || "")}</span></span>`).join("");
  }
  function spark(vals, w, h) {
    if (!vals || vals.length < 2) return "";
    const lo = Math.min(0.5, ...vals), hi = 1;
    const pts = vals.map((v, i) => `${(i / (vals.length - 1) * (w - 4) + 2).toFixed(1)},${(h - 2 - ((v - lo) / (hi - lo || 1)) * (h - 4)).toFixed(1)}`).join(" ");
    return `<svg class="spark" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>`;
  }
  function renderSiteCards() {
    const box = byId("sitecards"); if (!box) return;
    const list = siteList();
    setText("sites-sum", list.length ? `${list.length} site${list.length > 1 ? "s" : ""} · ${list.filter((s) => s.parser_version).length} served by a parser` : "");
    if (!list.length) { box.innerHTML = `<p class="empty-line">Each site gets a row: its state, the sample stack, K, the re-check overlap and how many requests Laya and the parser answered.</p>`; return; }
    box.innerHTML = list.map((s) => {
      const N = num(s.n_learn, 10), n = Math.min(num(s.n, 0), N);
      const slots = N <= 30 ? Array.from({ length: N }, (_, i) => `<i class="${i < n ? "f" : ""}"></i>`).join("") : `<span class="hint">${n} of ${N}</span>`;
      const tot = (s.laya_n || 0) + (s.parser_n || 0), lp = tot ? (100 * (s.laya_n || 0) / tot) : 0;
      const ov = s.overlap && s.overlap.length ? s.overlap[s.overlap.length - 1] : null;
      const st = s.state || "learning";
      const more = Math.max(0, num(s.n, 0) - N);
      const desc = {
        learning: `Laya answers. ${n} of ${N} samples stacked for the writer.`,
        building: `The writer builds a parser from ${N} samples${more ? `; ${more} more stacked meanwhile` : ""}. Laya still answers.`,
        serving: `Parser v${esc(s.parser_version || "?")} answers. Laya re-checks every ${esc(s.k != null ? s.k : "K")}th request.`,
        repairing: "A re-check disagreed: the writer repairs the parser.",
        degraded: "A check failed: K is back at the bottom rung.",
        "laya only": "No parser could be built. Laya keeps answering.",
        listing: "The list engine reads every list page (its rules, then Laya-listing): no per-site parser."
      }[st] || "";
      return `<div class="srow" data-key="${esc(s.key)}">
        <div class="s-host">${siteMark(s, 12)}<span class="h" title="${esc(s.host)}">${esc(s.host)}</span><span class="state ${esc(st.replace(/\s+/g, "-"))}">${esc(STATE_LABEL[st] || st)}</span></div>
        <p class="s-desc">${desc}</p>
        <dl class="s-meta"><div><dt>Type</dt><dd>${esc(s.page_type ? modelName(s.page_type) : "?")}</dd></div><div><dt>K</dt><dd>${s.k != null ? esc(s.k) : "–"}</dd></div><div><dt>Parser</dt><dd>${s.parser_version ? "v" + esc(s.parser_version) : "–"}</dd></div><div><dt>Overlap</dt><dd>${ov != null ? (+ov).toFixed(2) : "–"}</dd></div></dl>
        <div class="s-viz"><div class="stackrow" role="img" aria-label="Stack: ${num(s.n, 0)} samples, the writer starts at ${N}">${slots}${more ? `<span class="more">+${more}</span>` : ""}</div>
          <div class="split" role="img" aria-label="Laya ${s.laya_n || 0} requests, parser ${s.parser_n || 0}"><span class="l" style="width:${lp.toFixed(1)}%"></span><span class="p" style="width:${tot ? (100 - lp).toFixed(1) : 0}%"></span></div>
          <div class="splitlbl"><span>Laya ${s.laya_n || 0}</span>${spark(s.overlap, 56, 14)}<span>Parser ${s.parser_n || 0}</span></div></div>
      </div>`;
    }).join("");
  }
  function confCell(c) {
    if (c == null || isNaN(+c)) return `<span class="conf none">–</span>`;
    const v = Math.max(0, Math.min(1, +c));
    return `<span class="conf${v < 0.6 ? " low" : ""}"><span class="t"><i style="width:${(v * 100).toFixed(0)}%"></i></span><b>${v.toFixed(2)}</b></span>`;
  }
  function valStr(v) { return v == null || v === "" ? "" : (Array.isArray(v) ? v.map((x) => (x == null ? "" : String(x))).join(" › ") : typeof v === "object" ? JSON.stringify(v) : typeof v === "boolean" ? (v ? "yes" : "no") : String(v)); }
  function jsonHTML(o) {
    const s = JSON.stringify(o, null, 2); if (!s) return "";
    return esc(s).replace(/(&quot;(?:[^&]|&(?!quot;))*?&quot;)(\s*:)?|\b(-?\d+(?:\.\d+)?)\b|\b(true|false|null)\b/g, (m, str, colon, n, lit) => {
      if (str) return colon ? `<span class="k">${str}</span>${colon}` : `<span class="s">${str}</span>`;
      if (lit) return `<span class="l">${lit}</span>`;
      return `<span class="n">${n}</span>`;
    });
  }
  function optionsHTML(opt, pickFields) {
    if (!opt || !opt.fields || !opt.fields.length) return `<p class="note">Options appear when Laya reads a page. A parser has none: it reads fixed spots on the page.</p>`;
    const picked = {};
    (pickFields || []).forEach((f) => { picked[f.name] = valStr(f.value); });
    return `<div class="opts">` + opt.fields.map((f0) => {
      let marked = false;
      const ops = (f0.options || []).slice().sort((a, b) => num(b.score, 0) - num(a.score, 0)).slice(0, 5);
      const pv = picked[f0.name] != null ? picked[f0.name] : (f0.value != null ? valStr(f0.value) : (ops[0] ? valStr(ops[0].value) : null));
      return `<div class="opt-f"><div class="fn"><span title="${esc(f0.name)}">${esc(label(f0.name))}</span><span class="cnt">${ops.length} option${ops.length === 1 ? "" : "s"}</span></div>` +
        (ops.length ? ops.map((o) => { const is = !marked && valStr(o.value) === pv; if (is) marked = true; return `<div class="opt${is ? " pick" : ""}"><span class="ck" aria-hidden="true"></span><span class="ov">${esc(clip(valStr(o.value) || "(empty)", 90))}</span><span class="os">${o.score != null ? (+o.score).toFixed(2) : ""}</span>${is ? '<span class="sr"> (picked)</span>' : ""}</div>`; }).join("") : `<div class="opt pick"><span class="ck"></span><span class="ov">${esc(clip(pv, 90))}</span><span class="os"></span></div>`) + `</div>`;
    }).join("") + `</div>`;
  }
  /* a list page's answer (the list engine, public demo): each list with its first entries */
  function listHTML(lv) {
    const lists = (lv && lv.lists) || [];
    if (!lists.length) return `<p class="empty-line">The list engine found no list on this page.</p>`;
    return lists.map((L, i) => `<p class="resline">${esc(L.role === "main" ? "Main list" : "List " + (i + 1) + (L.role ? " (" + L.role + ")" : ""))} · ${esc(L.n)} entr${L.n === 1 ? "y" : "ies"}${L.n > (L.items || []).length ? `, the first ${(L.items || []).length} shown` : ""}</p>` +
      `<table class="ft"><caption class="sr">Entries of list ${i + 1}</caption><colgroup><col class="f"><col class="v"><col class="c"></colgroup><thead><tr><th scope="col">Entry</th><th scope="col">Title</th><th scope="col">Price</th></tr></thead><tbody>` +
      (L.items || []).map((it, j) => `<tr><th scope="row" class="fn">${j + 1}${it.type && it.type !== "entry" ? ` <span class="hint">${esc(it.type)}</span>` : ""}</th><td class="v">${it.title ? esc(clip(valStr(it.title), 140)) : `<span class="empty-v">no title</span>`}</td><td>${it.price != null && it.price !== "" ? esc(valStr(it.price)) + (it.currency ? " " + esc(it.currency) : "") : "–"}</td></tr>`).join("") +
      `</tbody></table>`).join("");
  }
  function renderResult() {
    const meta = byId("res-meta"), body = byId("res-body"); if (!body) return;
    const r = S.last.result;
    $$("#res-view [role=tab]").forEach((b) => { const v = b.dataset.v === S.resView; b.setAttribute("aria-selected", String(v)); b.tabIndex = v ? 0 : -1; });
    if (!r) {
      if (meta) meta.innerHTML = `<span class="muted">No result yet</span>`;
      body.innerHTML = `<p class="empty-line">Results appear here as requests finish: each field with its value, Laya's confidence and where the value came from.</p>`;
      return;
    }
    const site = S.sites[r.key];
    const tm = r.timings_ms || {};
    const tms = Object.keys(tm).filter((k) => tm[k] != null && !isNaN(+tm[k])).map((k) => `${label(k)} ${Math.round(tm[k])} ms`).join(" · ");
    if (meta) meta.innerHTML = `<span class="route ${esc(r.route)}">${esc(ROUTE_LABEL[r.route] || r.route)}</span>${siteMark(site, 11)}<span class="u" title="${esc(r.url)}">${esc(r.url || r.host)}</span>`;
    const recLine = r.recorded ? `<p class="recorded">${ICON("info")}<span>${esc(r.recorded)}</span></p>` : "";
    const found = r.fields.filter((f) => f.value != null && f.value !== "").length;
    const rs = r.res;
    const keyLine = rs ? `<p class="resline keyline">Key <code>${esc(rs.key || "")}</code>${rs.template > 1 ? ` · template ${esc(rs.template)}` : ""} · from ${esc(KEY_HOW[rs.chosen_by] || rs.chosen_by)}${rs.similarity != null ? ` · structure ${(+rs.similarity).toFixed(2)}` : ""}${rs.router ? ` · router ${esc(modelName(rs.router.type) || "none")} ${rs.router.score != null ? (+rs.router.score).toFixed(2) : ""}${rs.router.ms != null ? ` (${Math.round(rs.router.ms)} ms)` : ""}` : ""}</p>`
      + (rs.mismatch ? `<p class="note warn">The page looks like ${esc(modelName(rs.mismatch.looks_like) || "none of the types")} (by ${esc(rs.mismatch.by)}${rs.mismatch.score != null ? ", " + (+rs.mismatch.score).toFixed(2) : ""}), not ${esc(modelName(rs.mismatch.given))}: Laya answered, and the page went on no stack.</p>` : "")
      + (rs.guard && rs.guard.ok === false && !rs.mismatch ? `<p class="note">Outside this key's template${rs.guard.reason ? " (" + esc(rs.guard.reason) + ")" : ""}: Laya answered, not the parser.</p>` : "") : "";
    const metaLine = recLine + `<p class="resline">${esc(r.page_type ? modelName(r.page_type) : "")}${r.fields.length ? ` · ${found} of ${r.fields.length} fields found` : ""}${tms ? " · " + esc(tms) : ""}</p>` + keyLine;
    if (S.resView === "json") { body.innerHTML = metaLine + `<pre class="json" tabindex="0" aria-label="The raw JSON of the result">${jsonHTML(r.raw && r.raw.data ? r.raw.data : r)}</pre>`; return; }
    if (S.resView === "options") {
      const opt = S.last.options && S.last.options.host === r.host ? S.last.options : (r.fields.some((f) => f.options && f.options.length) ? { fields: r.fields } : S.last.options);
      body.innerHTML = metaLine + (r.route === "parser" ? `<p class="note">This answer came from the parser. Below: Laya's options and picks from its last read of ${esc(r.host)}.</p>` : "") + optionsHTML(opt, S.last.pick && S.last.pick.host === r.host ? S.last.pick.fields : r.fields);
      return;
    }
    const lv = r.route === "listing" && r.raw && r.raw.data ? r.raw.data.list_view : null;
    if (lv) { body.innerHTML = metaLine + listHTML(lv); return; }
    if (!r.fields.length) { body.innerHTML = metaLine + `<p class="empty-line">This answer has no fields: its page type is switched off, or the page was not read.</p>`; return; }
    body.innerHTML = metaLine + `<table class="ft"><caption class="sr">Fields of the last result</caption><colgroup><col class="f"><col class="v"><col class="c"><col class="s"></colgroup>
      <thead><tr><th scope="col">Field</th><th scope="col">Value</th><th scope="col">Confidence</th><th scope="col">Source</th></tr></thead><tbody>` +
      r.fields.map((f) => {
        const v = valStr(f.value);
        const src = String(f.source || (v ? r.route : "") || "");
        const sc = /parser|spec|css|xpath/.test(src) ? "parser" : /markup|ld|json|micro/.test(src) ? "markup" : /laya|model/.test(src) ? "laya" : "";
        return `<tr><th scope="row" class="fn" title="${esc(f.name)}">${esc(label(f.name))}</th><td class="v${v ? "" : " empty-v"}">${v ? esc(clip(v, 160)) : "not on the page"}</td><td>${confCell(f.confidence)}</td><td>${src ? `<span class="src ${sc}">${esc(label(src))}</span>` : "–"}</td></tr>`;
      }).join("") + `</tbody></table>`;
  }

  /* event log: readable lines; the raw event type is in the tooltip */
  const GROUP = (t) => t.startsWith("request") || t.startsWith("fetch") || t === "result" || t === "stack.update" ? "request" : t.startsWith("router") || t.startsWith("model") ? "model" : t.startsWith("writer") || t.startsWith("check") || t.startsWith("shot") ? "writer" : t.startsWith("parser") || t.startsWith("laya") || t.startsWith("k.") || t.startsWith("repair") ? "parser" : t === "error" ? "error" : "other";
  const TYPE_WORD = { "request.start": "Request", "fetch.done": "Fetch", "router.scores": "Router", "model.options": "Options", "model.pick": "Laya", result: "Result", "stack.update": "Stack", "writer.start": "Writer", "writer.attempt": "Writer", "writer.done": "Writer", "check.result": "Check", "shot.ready": "Screenshot", "parser.active": "Parser", "laya.check": "Re-check", "k.change": "K", "repair.start": "Repair", error: "Error", "run.start": "Run", "run.done": "Run", "run.stopped": "Run" };
  function logLine(e, msg, site) {
    const ol = byId("logl"); if (!ol) return;
    const empty = ol.querySelector(".emptyl"); if (empty) empty.remove();
    const li = document.createElement("li");
    const g = GROUP(e.type);
    li.dataset.g = g;
    li.innerHTML = `<span class="tm">${fmtClock(e.t)}</span><span class="ky">${site ? siteMark(site, 9) + esc(clip(site.host, 22)) : "–"}</span><span class="ty ${esc(g)}" title="${esc(e.type)}">${esc(TYPE_WORD[e.type] || label(e.type.split(".")[0]))}</span><span class="ms">${esc(msg)}</span>`;
    const f = byId("log-filter") ? byId("log-filter").value : "";
    if (f && f !== g) li.hidden = true;
    ol.appendChild(li);
    while (ol.children.length > 600) ol.firstChild.remove();
    const follow = byId("log-follow");
    if (!follow || follow.checked) ol.scrollTop = ol.scrollHeight;
  }
  function renderLog() { const ol = byId("logl"); if (ol && !ol.children.length) ol.innerHTML = `<li class="emptyl">Waiting for events. Press Run or Demo.</li>`; }
  function clearLog() { const ol = byId("logl"); if (ol) ol.innerHTML = ""; renderLog(); }
  function bindLog() {
    on("log-filter", "change", () => {
      const f = byId("log-filter").value;
      $$("#logl li").forEach((li) => { if (!li.classList.contains("emptyl")) li.hidden = !!f && li.dataset.g !== f; });
      const follow = byId("log-follow"); if (!follow || follow.checked) byId("logl").scrollTop = byId("logl").scrollHeight;
    });
    on("log-clear", "click", clearLog);
    on("log-replay", "click", replayRecorded);
  }

  /* ---------------- the map's tooltips: what each element is (one data file, tooltips.json) and its live state ----------
     Hover, keyboard focus or a tap shows a small overlay beside the element; it never moves the page. A click (or a tap)
     pins it; Esc, a click elsewhere or leaving the element hides it. role=tooltip, aria-describedby on the element. */
  const TIPS = { data: null, target: null, id: null, pinned: false, want: null };
  const TIP_SEL = "[data-tip], #viz [data-id]";
  async function loadTips() {
    const src = (document.querySelector('meta[name="pg-tips"]') || {}).content;
    if (!src) { TIPS.data = {}; return; }
    try { const r = await fetch(src, { cache: "no-cache" }); TIPS.data = r.ok ? ((await r.json()).entries || {}) : {}; } catch (_) { TIPS.data = {}; }
    if (TIPS.want) { const w = TIPS.want; TIPS.want = null; showTip(w.el, w.pinned); }
  }
  const tipIdOf = (el) => { const t = el.getAttribute("data-tip"); if (t) return t; const id = el.getAttribute("data-id"); return !id ? null : id.startsWith("m:") ? "model." + id.slice(2) : id; };
  function tipTarget(node) {
    const t = node && node.closest ? node.closest(TIP_SEL) : null;
    return t && (t.closest("#viz") || t.closest("#legend")) ? t : null;
  }
  function tipLive(el, id) {
    const c = S.config, a = cfgA(), L = S.last, D = S.demo && S.demoSettings ? S.demoSettings : null;
    const rows = [];
    const add = (k, v) => { if (v != null && v !== "") rows.push(`<li><span class="k">${esc(k)}</span> ${v}</li>`); };
    if (id === "url") add("Last", L.url ? `<code>${esc(clip(L.url, 48))}</code>` : "no request yet");
    else if (id === "fetch" || id === "markup") {
      add("Fetch", esc(fetchWord((c.fetch && c.fetch.mode) || "live"))); add("Page markup", c.use_markup ? "on" : "off");
      const f = L.fetch || {}; if (f.bytes) add("Last page", `${Math.round(f.bytes / 1024)} kB${f.ms != null ? " in " + Math.round(f.ms) + " ms" : ""}`);
    } else if (id === "router" || id === "models") {
      if (!c.router.enabled) add("Router", `off: every request goes to ${esc(modelName(S.manualType))}`);
      else if (L.scores && Object.keys(L.scores).length) {  // the model ids only (a router class with an alias, list_page, is shown once)
        const top = Object.keys(L.scores).filter((k) => k === "none" || S.models.some((m) => m.id === k)).map((k) => [k, +L.scores[k]]).sort((x, y) => y[1] - x[1]).slice(0, 3);
        add("Last page", top.map(([k, v]) => `${esc(shortName(k))} ${v.toFixed(2)}`).join(" · "));
      }
      else if (L.win) add("Last page", esc(modelName(L.win)));
      else add("Router", "on; scores show with the first request");
    } else if (id.startsWith("model.")) {
      const mid = id.slice(6), m = S.models.find((x) => x.id === mid) || {};
      add("Status", c.models[mid] !== false ? "on" : "off (Settings, Pipeline)");
      add("State", esc(m.state || (S.mock || !S.online ? "mock: no model loaded" : (m.loaded ? "loaded" : "loads on first use"))));
      if (m.note) add("Why", esc(m.note));
      if (L.scores && L.scores[mid] != null) add("Router score", (+L.scores[mid]).toFixed(2));
    } else if (id === "manual") {
      add("Page type", esc(modelName(S.manualType))); add("Router", c.router.enabled ? "on" : "off");
    } else if (id === "pick") {
      if (L.options && L.options.fields) { const n = L.options.fields.reduce((t, f) => t + (f.options ? f.options.length : 0), 0); add("Last read", `${esc(modelName(L.options.page_type))}: ${L.options.fields.length} fields, ${n} options`); }
      else add("Last read", "none yet");
    } else if (id === "result") {
      const r = L.result; add("Last", r ? `${esc(ROUTE_LABEL[r.route] || r.route)} · ${r.fields.filter((f) => f.value != null && f.value !== "").length} of ${r.fields.length} fields` : "no result yet");
    } else if (id === "stack" || id === "edge.sample") {
      const N0 = D ? D.n_learn : a.n_learn; add("N", esc(N0));
      siteList().slice(0, 3).forEach((x) => add(x.host, `${Math.min(num(x.n, 0), num(x.n_learn, N0))} of ${num(x.n_learn, N0)}`));
    } else if (id === "writer" || id === "edge.newparser") {
      const prov = (c.llm && c.llm.provider) || "local", keys = (c.llm && c.llm.keys) || {};
      add("Provider", esc(PROVIDERS[prov] ? PROVIDERS[prov].label : prov) + " · " + esc((c.llm.models && c.llm.models[prov]) || "default"));
      add("Key", keys[prov] ? "stored" : (prov === "local" ? "not needed" : "none stored"));
      add("Now", S.writer.state === "working" ? "writing for " + esc(S.writer.host || "?") : "idle");
      const nj = Object.keys(S.wj).length; if (nj) add("Jobs", nj);
    } else if (id === "checks" || id === "edge.golive") {
      const dc = a.double_check || {}, CK = (S.checkKey && S.checks[S.checkKey]) || {};
      const W = { samples: "samples", shots: "screenshots", backend: "backend", laya2: "Laya double check" };
      const onl = ["samples"].concat(a.screenshots && a.screenshots.enabled ? ["shots"] : [], dc.enabled && (dc.method === "backend" || dc.method === "both") ? ["backend"] : [], dc.enabled && (dc.method === "laya" || dc.method === "both") ? ["laya2"] : []);
      add("On", onl.map((k) => W[k]).join(", "));
      const res = Object.keys(CK).map((k) => `${W[k] || k}: ${CK[k].ok === null ? "not run" : CK[k].ok ? "pass" : "fail"}`);
      if (res.length) add("Last", esc(res.join(" · ")));
    } else if (id === "parser" || id === "edge.fast") {
      const live = siteList().filter((x) => x.parser_version);
      if (live.length) live.slice(0, 3).forEach((x) => add(x.host, `v${esc(x.parser_version)} · K ${esc(x.k != null ? x.k : "?")}`)); else add("Now", "no parser yet");
    } else if (id === "kloop" || id === "edge.recheck") {
      const lad = D ? D.k_ladder : (a.k_ladder && a.k_ladder.length ? a.k_ladder : [a.k_start]);
      add("Ladder", esc(lad.join(" · ")));
      siteList().filter((x) => x.parser_version && x.k != null).slice(0, 3).forEach((x) => add(x.host, "K " + esc(x.k)));
      const lc = S.layaChecks[S.layaChecks.length - 1];
      if (lc) add("Last re-check", `${lc.agree ? "agrees" : "disagrees"}${lc.overlap != null ? " · overlap " + (+lc.overlap).toFixed(2) : ""}`);
    } else if (id === "site") {
      const x = S.sites[el.getAttribute("data-key")];
      if (x) { add("Key", `<code>${esc(x.key)}</code>`); add("State", esc(STATE_LABEL[x.state] || x.state || "")); add("Requests", `${x.laya_n || 0} by Laya, ${x.parser_n || 0} by a parser`); if (x.parser_version) add("Parser", `v${esc(x.parser_version)} · K ${esc(x.k != null ? x.k : "?")}`); }
    }
    return rows.length ? `<ul class="tip-live">${rows.join("")}</ul>` : "";
  }
  function tipHTML(el, id) {
    const d = TIPS.data[id] || {};
    let title = d.title || id;
    if (id.startsWith("model.")) title = "Laya model: " + modelName(id.slice(6));
    if (id === "site") { const x = S.sites[el.getAttribute("data-key")]; if (x) title = x.host; }
    return `<p class="tip-t">${esc(title)}</p>${d.text ? `<p class="tip-x">${esc(d.text)}</p>` : ""}${tipLive(el, id)}`;
  }
  function placeTip(el, tip) {
    const r = el.getBoundingClientRect(), m = 8, vw = document.documentElement.clientWidth, vh = window.innerHeight;
    tip.style.maxWidth = Math.min(360, vw - 2 * m) + "px";
    tip.style.left = "0px"; tip.style.top = "0px";
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    let x = r.left + r.width / 2 - tw / 2, y = r.top - th - 10, side = "above";
    if (y < m) { y = r.bottom + 10; side = "below"; }
    if (y + th > vh - m) { y = Math.max(m, vh - th - m); side = "side"; }
    x = Math.max(m, Math.min(x, vw - tw - m));
    tip.style.left = Math.round(x) + "px"; tip.style.top = Math.round(y) + "px"; tip.dataset.side = side;
  }
  function unmark(el) {  // the element no longer described: its own title back (the site inspector sets one on the legend)
    el.removeAttribute("aria-describedby");
    if (el.dataset.tipTitle != null) { el.setAttribute("title", el.dataset.tipTitle); delete el.dataset.tipTitle; }
  }
  function showTip(el, pinned) {
    const tip = byId("tip"); if (!el || !tip) return;
    if (!TIPS.data) { TIPS.want = { el, pinned }; return; }
    const id = tipIdOf(el); if (!id || !TIPS.data[id]) return;
    if (TIPS.target && TIPS.target !== el) unmark(TIPS.target);
    TIPS.target = el; TIPS.id = id; TIPS.pinned = !!pinned;
    if (el.hasAttribute("title")) { el.dataset.tipTitle = el.getAttribute("title"); el.removeAttribute("title"); }  // no second, native tooltip
    tip.innerHTML = tipHTML(el, id);
    tip.hidden = false;
    tip.classList.toggle("pinned", TIPS.pinned);
    el.setAttribute("aria-describedby", "tip");
    placeTip(el, tip);
  }
  function hideTip(force) {
    const tip = byId("tip");
    if (!tip || tip.hidden) { TIPS.target = null; TIPS.pinned = false; return; }
    if (TIPS.pinned && !force) return;
    tip.hidden = true;
    if (TIPS.target) unmark(TIPS.target);
    if (TIPS.pinned) Viz().select(null);
    TIPS.target = null; TIPS.pinned = false;
  }
  function refreshTip() {
    const tip = byId("tip"); if (!TIPS.target || !tip || tip.hidden) return;
    if (!document.contains(TIPS.target)) {  // redrawn (the legend on each update): follow the element that took its place
      const o = TIPS.target, id = o.getAttribute("data-id"), tp = o.getAttribute("data-tip"), k = o.getAttribute("data-key");
      const nu = id ? $(`#viz [data-id="${CSS.escape(id)}"]`) : tp ? $(`[data-tip="${CSS.escape(tp)}"]${k ? `[data-key="${CSS.escape(k)}"]` : ""}`) : null;
      if (!nu || !tipTarget(nu)) { hideTip(true); return; }
      TIPS.target = nu; nu.setAttribute("aria-describedby", "tip");
      if (nu.hasAttribute("title")) { nu.dataset.tipTitle = nu.getAttribute("title"); nu.removeAttribute("title"); }
    }
    tip.innerHTML = tipHTML(TIPS.target, TIPS.id); placeTip(TIPS.target, tip);
  }
  const mapEl = (id) => $(`#viz [data-id="${CSS.escape(id)}"]`) || $(`#viz [data-tip="${CSS.escape(id)}"]`);
  function showTipById(id, pinned) { const el = mapEl(id); if (el) { showTip(el, pinned); if (pinned) Viz().select(id); } }
  let lastPointer = "mouse";
  function tapOrClick(el, id) {  // a mouse click (or Enter) shows the tooltip like a hover; a tap pins it, a second tap or a tap elsewhere hides it
    if (lastPointer !== "touch") { if (TIPS.target !== el) showTip(el, false); return; }
    if (TIPS.pinned && TIPS.target === el) { hideTip(true); return; }
    showTip(el, true); if (id) Viz().select(id);
  }
  function onMapClick(id) { const el = mapEl(id); if (el) tapOrClick(el, id); }
  function wireTips() {
    document.addEventListener("pointerover", (e) => { if (e.pointerType === "touch" || TIPS.pinned) return; const t = tipTarget(e.target); if (t && t !== TIPS.target) showTip(t, false); });
    document.addEventListener("pointerout", (e) => {  // leaving for a spot with no tooltip hides it (another element's pointerover shows its own)
      if (e.pointerType === "touch" || !TIPS.target || TIPS.pinned) return;
      const t = tipTarget(e.target), to = e.relatedTarget ? tipTarget(e.relatedTarget) : null;
      if (t && !to) hideTip(false);
    });
    document.addEventListener("focusin", (e) => { const t = tipTarget(e.target); if (t) showTip(t, false); });
    document.addEventListener("focusout", (e) => { const t = tipTarget(e.target); if (t && t === TIPS.target) hideTip(true); });
    document.addEventListener("pointerdown", (e) => {
      lastPointer = e.pointerType || "mouse";
      const t = tipTarget(e.target);
      if (t && t.closest("#legend")) { hideTip(true); return; }  // a site in the legend opens the site inspector
      if (TIPS.pinned && !t) hideTip(true);
    }, true);
    document.addEventListener("click", (e) => {  // labels and edges (no click of their own); steps go through onMapClick
      const t = tipTarget(e.target);
      if (!t || t.closest("#legend") || (t.hasAttribute("data-id") && t.closest("#viz"))) return;
      tapOrClick(t, null);
    });
    window.addEventListener("scroll", (e) => {  // the page scrolls: the tooltip follows its element, and goes when it leaves the screen
      const t = TIPS.target; if (!t || (e.target !== document && !(e.target.contains && e.target.contains(t)))) return;
      const r = t.getBoundingClientRect();
      if (r.bottom < 0 || r.top > window.innerHeight) hideTip(true); else placeTip(t, byId("tip"));
    }, { passive: true, capture: true });
    window.addEventListener("resize", () => { if (TIPS.target) hideTip(true); });
  }
  /* the 2D | 3D switch beside the theme button: the choice is kept (localStorage) and ?view=2d|3d works */
  function setView(name) {
    if (name === VIEW.current() || !VIEW.use(name)) return;
    hideTip(true);
    document.documentElement.dataset.view = name;
    store.set("view", name);
    try { const u = new URL(location.href); if (u.searchParams.has("view")) { u.searchParams.set("view", name); history.replaceState(history.state, "", u); } } catch (_) {}
    markView();
  }
  function markView() { $$("#view-switch button[data-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === VIEW.current()))); }
  function openShot(src, cap) {
    const dlg = byId("shotbox"); if (!dlg || !dlg.showModal) return;
    const img = byId("shotbox-img"); if (img) img.src = src;
    setText("shotbox-cap", cap || "");
    dlg.showModal();
  }


  /* ---------------- shared markup: filled into empty containers, so every UI has the same controls and ids ---------------- */
  const TPL = {
    drawer: () => `<header class="drawer-head"><h2 id="drawer-title">Settings</h2><button type="button" class="xbtn" data-close-drawer aria-label="Close the settings without saving">${ICON("close")}</button></header>
<div class="drawer-tabs" role="tablist" aria-label="Settings sections">
  <button type="button" role="tab" id="tab-pipe" aria-controls="pane-pipe" aria-selected="true">Pipeline</button>
  <button type="button" role="tab" id="tab-auto" aria-controls="pane-auto" aria-selected="false" tabindex="-1">Autoparser</button>
  <button type="button" role="tab" id="tab-writer" aria-controls="pane-writer" aria-selected="false" tabindex="-1">Parser writer</button>
</div>
<div class="drawer-body">
  <p class="demo-note" id="demo-note" hidden></p>
  <section class="pane" id="pane-pipe" role="tabpanel" aria-labelledby="tab-pipe">
    <div class="set"><div class="set-row"><div><span class="set-t" id="lbl-router">Page-type router</span><span class="set-d">The twelfth model picks each page's type. Off: you pick the type.</span></div><label class="switch"><input type="checkbox" id="set-router" aria-labelledby="lbl-router"><i></i></label></div>
      <div class="set-row sub" id="row-manual-type" hidden><label class="mini" for="set-type">Page type for every request</label><select id="set-type"></select></div></div>
    <div class="set"><span class="set-t">Page-type models <span class="hint" id="models-on"></span></span><span class="set-d">A model that is off is never picked: its pages get no answer.</span><div class="models" id="set-models" role="group" aria-label="Switch each page-type model on or off"></div></div>
    <div class="set"><div class="set-row"><div><span class="set-t" id="lbl-markup">Page markup first</span><span class="set-d">Use the page's JSON-LD and meta tags as evidence when they agree with Laya.</span></div><label class="switch"><input type="checkbox" id="set-markup" aria-labelledby="lbl-markup"><i></i></label></div></div>
    <div class="set"><span class="set-t" id="lbl-fetch">Fetch</span><span class="set-d">Live: this machine fetches each page. Stored pages: pages saved on disk. Your HTML: the caller sends the page.</span>
      <div class="seg" role="radiogroup" aria-labelledby="lbl-fetch" id="set-fetch" style="margin-top:10px"><button type="button" role="radio" data-v="live">Live</button><button type="button" role="radio" data-v="replay">Stored pages</button><button type="button" role="radio" data-v="html">Your HTML</button></div></div>
  </section>
  <section class="pane" id="pane-auto" role="tabpanel" aria-labelledby="tab-auto" hidden>
    <div class="set"><div class="set-row"><div><label class="set-t" for="set-nlearn">Parser start</label><span class="set-d">The writer starts at this request of a site (N).</span></div><span class="stepper"><button type="button" data-step="-1" data-for="set-nlearn" aria-label="Parser start: one less">−</button><input type="number" id="set-nlearn" min="1" max="200" inputmode="numeric"><button type="button" data-step="1" data-for="set-nlearn" aria-label="Parser start: one more">+</button></span></div></div>
    <div class="set"><div class="set-row"><div><label class="set-t" for="set-kstart">Laya check</label><span class="set-d">Once a parser serves, Laya re-checks every K-th request. K starts here.</span></div><span class="stepper"><button type="button" data-step="-1" data-for="set-kstart" aria-label="K: one less">−</button><input type="number" id="set-kstart" min="1" max="1000" inputmode="numeric"><button type="button" data-step="1" data-for="set-kstart" aria-label="K: one more">+</button></span></div>
      <label class="set-d" for="set-ladder" style="margin-top:14px">K ladder: K climbs these rungs while the re-checks agree</label><input type="text" id="set-ladder" spellcheck="false" autocomplete="off"><div class="ladder" id="ladder-view" aria-hidden="true"></div></div>
    <div class="set"><div class="set-row"><div><span class="set-t" id="lbl-double">Double check</span><span class="set-d">One extra referee on one request of each site.</span></div><label class="switch"><input type="checkbox" id="set-double" aria-labelledby="lbl-double"><i></i></label></div>
      <div class="set-row sub" id="row-double"><label class="mini">At request <input type="number" id="set-double-at" min="1" max="1000" inputmode="numeric" data-allow-empty="1"></label>
        <div class="seg" role="radiogroup" aria-label="Referee for the double check" id="set-double-method"><button type="button" role="radio" data-v="backend">Backend endpoint</button><button type="button" role="radio" data-v="laya">Laya</button><button type="button" role="radio" data-v="both">Both</button></div></div></div>
    <div class="set"><div class="set-row"><div><span class="set-t" id="lbl-shots">Screenshots</span><span class="set-d">While a parser is checked, outline its parsed elements on screenshots of the pages.</span></div><label class="switch"><input type="checkbox" id="set-shots" aria-labelledby="lbl-shots"><i></i></label></div>
      <div class="set-row sub" id="row-shots"><label class="mini">Pages per job <input type="number" id="set-shots-pages" min="1" max="20" inputmode="numeric"></label></div></div>
  </section>
  <section class="pane" id="pane-writer" role="tabpanel" aria-labelledby="tab-writer" hidden>
    <p class="set-d" style="margin:16px 0 12px">The parser writer uses the provider marked In use: pick one, set its model and store its key.</p>
    <div class="providers" id="providers" role="radiogroup" aria-label="Provider for the parser writer"></div>
    <div class="prov-edit" id="prov-edit"></div>
    <p class="keynote">Keys stay on this machine (playground/data/keys.json), go only to their own provider and are shown masked. A key is stored as soon as you save it; the rest waits for Save settings.</p>
    <details class="skillbox"><summary>${ICON("doc")}The writer's instructions (SKILL.md)<span class="hint" id="skill-path">playground/skills/parser-writer/SKILL.md</span></summary><pre id="skill-text" tabindex="0">Loading…</pre></details>
  </section>
</div>
<footer class="drawer-foot"><span class="save-state" id="save-state" role="status" aria-live="polite"></span><button type="button" class="btn" data-close-drawer>Cancel</button><button type="button" class="btn primary" id="btn-save" disabled>Save settings</button></footer>`,
    replaybar: () => `<span class="replay-tag">Demo</span>
<div class="replay-progress" id="replay-progress" role="progressbar" aria-label="Demo progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><i id="replay-fill"></i></div>
<span class="replay-time" id="replay-time">0:00 / 0:00</span>
<div class="seg" role="radiogroup" aria-label="Demo speed" id="demo-speed"><button type="button" role="radio" data-speed="0.5">0.5×</button><button type="button" role="radio" data-speed="1">1×</button><button type="button" role="radio" data-speed="2">2×</button><button type="button" role="radio" data-speed="4">4×</button></div>
<button type="button" class="btn small" id="btn-replay-pause" aria-pressed="false">${ICON("pause")}<span class="btn-t">Pause</span></button>
<button type="button" class="btn small ghost" id="btn-replay-exit">Exit demo</button>`,
    shotbox: () => `<div class="shotbox-head"><p id="shotbox-cap"></p><button type="button" class="xbtn" data-close-shot aria-label="Close the screenshot">${ICON("close")}</button></div><img id="shotbox-img" alt="The screenshot with the parsed elements outlined">`,
    resview: () => `<button type="button" role="tab" data-v="fields" aria-selected="true">Fields</button><button type="button" role="tab" data-v="options" aria-selected="false" tabindex="-1">Options and pick</button><button type="button" role="tab" data-v="json" aria-selected="false" tabindex="-1">Raw JSON</button>`,
    logtools: () => `<label class="chk"><input type="checkbox" id="log-follow" checked> Follow</label>
<select id="log-filter" aria-label="Show events"><option value="">All events</option><option value="request">Requests</option><option value="model">Router and models</option><option value="writer">Writer and checks</option><option value="parser">Parser and K</option><option value="error">Errors</option></select>
<button type="button" class="btn small ghost" id="log-replay" title="Play the last run of this page again">Replay last run</button>
<button type="button" class="btn small ghost" id="log-clear">Clear</button>`
  };
  function hydrate() {
    [["drawer", "drawer"], ["replaybar", "replaybar"], ["shotbox", "shotbox"], ["res-view", "resview"], ["log-tools", "logtools"]].forEach(([id, t]) => {
      const el = byId(id); if (el && !el.children.length) el.innerHTML = TPL[t]();
    });
    $$("[data-icon]").forEach((el) => { el.outerHTML = ICON(el.dataset.icon, el.className || ""); });
  }

  /* ---------------- wire up ---------------- */
  function bindTop() {
    on("btn-run", "click", () => startRun(S.urls.slice()));
    on("btn-stop", "click", stopRun);
    on("btn-reset", "click", resetAll);
    on("btn-demo", "click", () => { if (S.demo) stopDemo(); else startDemo(); });
    on("btn-theme", "click", cycleTheme);
    wireTips();
    $$("#view-switch button[data-view]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
    on("welcome-demo", "click", () => startDemo());
    on("welcome-sites", "click", () => { const i = byId("urls-in"); if (i) i.focus(); });
    $$("[data-disclose]").forEach((b) => b.addEventListener("click", () => {
      const t = byId(b.getAttribute("aria-controls")); const open = b.getAttribute("aria-expanded") !== "true";
      b.setAttribute("aria-expanded", String(open)); if (t) t.hidden = !open;
    }));
    on("btn-replay-pause", "click", togglePause);
    on("btn-replay-exit", "click", () => stopDemo());
    $$("#demo-speed [data-speed]").forEach((b) => b.addEventListener("click", () => setSpeed(+b.dataset.speed)));
    $$("#res-view [role=tab]").forEach((b) => {
      b.addEventListener("click", () => { S.resView = b.dataset.v; renderResult(); });
      b.addEventListener("keydown", (e) => {
        const ts = $$("#res-view [role=tab]"); const i = ts.indexOf(b); let j = null;
        if (e.key === "ArrowRight") j = (i + 1) % ts.length; else if (e.key === "ArrowLeft") j = (i + ts.length - 1) % ts.length;
        if (j == null) return; S.resView = ts[j].dataset.v; renderResult(); ts[j].focus(); e.preventDefault();
      });
    });
    on("shotbox", "click", (e) => { if (e.target.id === "shotbox" || e.target.closest("[data-close-shot]")) byId("shotbox").close(); });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && TIPS.target) hideTip(true);
      if (e.key === " " && S.demo && e.target === document.body) { e.preventDefault(); togglePause(); }
    });
  }

  window.PG = { S, ingest, startDemo, stopDemo, togglePause, setSpeed, openInspector: (id) => showTipById(id, true), closeInspector: () => hideTip(true), showTip: showTipById, hideTip: () => hideTip(true), setView, view: () => VIEW.current(), openDrawer, closeDrawer, label, modelName, shortName, siteMark, esc, clip, num, icon: ICON, mark: MARK, ROUTE_LABEL, STATE_LABEL, reduced: () => REDUCED.matches };
  const start = () => { hydrate(); bindTop(); bindSettings(); bindSites(); bindLog(); boot(); };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();

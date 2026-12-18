/* The site inspector: an overlay window per site (lane I, phase 8). Any design loads it:
     <link rel="stylesheet" href="/_shared/inspector.css"><script src="/_shared/inspector.js"></script>
   then either marks its site elements with data-site="<host>" (a click, or Enter/Space, opens the site), or calls
   SiteInspector.mount({targets}) to have elements it already renders found and made clickable.
   API: SiteInspector.open(host, {key, request, tab, source}) · close() · openIndex() · mount(opts)
   Events on document: siteinspector:open / siteinspector:close (detail.host).
   Data: GET /pg/sites, /pg/sites/{host}[/requests|/build|/shots], /pg/requests/{id}, POST /pg/sites/fold (core/inspect.py).
   Same tab, no new tab, no window.open; Esc, the close button and the browser's Back close it; focus stays inside. */
(function () {
  "use strict";
  if (window.SiteInspector) return;

  const TABS = [["requests", "Requests"], ["build", "Parser build"], ["shots", "Screenshots"]];
  const ROUTE = { laya: "Laya", parser: "Parser", both: "Parser + Laya check", none: "No model" };
  const STATE = { LEARNING: "Learning", BUILDING: "Building", ACTIVE: "Active", DEGRADED: "Degraded",
                  REPAIRING: "Repairing", LAYA_ONLY: "Laya only" };
  const VERDICT = { ok: ["✓", "ok", "confirmed on the screenshot"], wrong: ["✗", "bad", "the page shows another value"],
                    missing: ["–", "bad", "empty, but the page shows it"], not_shown: ["?", "mut", "not visible on the page"],
                    missing_optional: ["–", "mut", "empty, optional"], stale: ["~", "mut", "stale"] };
  const S = { host: null, source: null, tab: "requests", key: "", route: "", rid: null, site: null, reqs: null,
              build: null, shots: null, buildKey: null, diff: 0, open: false, index: false, ret: null, timer: 0,
              pushed: false, gen: 0, box: null };

  /* ---------------- helpers ---------------- */
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => (n == null || isNaN(+n) ? "–" : (+n).toLocaleString("en-US"));
  const pct = (x, d) => (x == null || isNaN(+x) ? "–" : (100 * +x).toFixed(d == null ? 0 : d) + "%");
  const ms = (x) => (x == null || isNaN(+x) ? "–" : (+x >= 10000 ? (+x / 1000).toFixed(1) + " s" : fmt(Math.round(+x)) + " ms"));
  const money = (x, metered) => (metered === false ? "not metered" : x == null ? "–" : "$" + (+x).toFixed(2));
  const tm = (ts) => { if (!ts) return "–"; const d = new Date(ts * 1000); return isNaN(d) ? "–" : d.toLocaleTimeString("en-GB"); };
  const dt = (ts) => { if (!ts) return "–"; const d = new Date(ts * 1000); return isNaN(d) ? "–" : d.toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }); };
  const path = (u) => { try { const x = new URL(u); return (x.pathname + x.search) || "/"; } catch (_) { return String(u || ""); } };
  const short = (v, n) => { const s = v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v); return s.length > (n || 90) ? s.slice(0, (n || 90) - 1) + "…" : s; };
  const empty = (v) => v == null || v === "" || (Array.isArray(v) && !v.length) || (typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length);
  const val = (v, n) => (empty(v) ? `<span class="si-mut">empty</span>` : `<span title="${esc(typeof v === "object" ? JSON.stringify(v) : String(v))}">${esc(short(Array.isArray(v) ? v.join(" › ") : typeof v === "boolean" ? (v ? "yes" : "no") : v, n || 80))}</span>`);
  const typeName = (t) => ({ ecommerce_product: "Product", real_estate_listing: "Real estate", listing_page: "List page", list_page: "List page", news_article: "Article", job_posting: "Job", vehicle_listing: "Vehicle ad", hotel_or_travel: "Hotel or travel", local_business: "Local business", reviews: "Reviews", event: "Event", discussion: "Discussion" }[t] || t || "?");
  const tplName = (t) => (t ? "template " + String(t).replace(/^t/, "") : "");
  const keyLabel = (k) => `${typeName(k.page_type)}${k.template ? " (" + tplName(k.template) + ")" : ""} · ${k.pattern || "/*"}`;
  const FOUND = { pattern: "URL pattern", signature: "page structure", url_hint: "URL words", router: "router", new: "new key" };
  const stateChip = (s) => `<span class="si-state s-${esc(String(s || "").toLowerCase())}">${esc(STATE[s] || s || "?")}</span>`;
  const routeChip = (r) => `<span class="si-route r-${esc(r || "none")}">${esc(ROUTE[r] || r || "pending")}</span>`;
  const jsonPre = (o) => {
    const s = JSON.stringify(o, null, 2); if (s == null) return "";
    return esc(s).replace(/(&quot;(?:[^&]|&(?!quot;))*?&quot;)(\s*:)?|\b(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\b|\b(true|false|null)\b/g, (m, str, colon, num, lit) => {
      if (str) return colon ? `<span class="j-k">${str}</span>${colon}` : `<span class="j-s">${str}</span>`;
      if (lit) return `<span class="j-l">${lit}</span>`;
      return `<span class="j-n">${num}</span>`;
    });
  };
  async function api(p) {
    const r = await fetch(p, { headers: { Accept: "application/json" } });
    let d = null; try { d = await r.json(); } catch (_) { /* not JSON */ }
    if (!r.ok) throw new Error((d && d.detail) || `${r.status} ${r.statusText}`);
    return d;
  }
  const q = (s) => encodeURIComponent(s);
  const srcQ = () => (S.source && S.source !== "page" ? `source=${q(S.source)}` : "");

  /* the in-page demo (ui/shared/demo-run.json plays in the browser: the server never sees it): the events played so
     far go to POST /pg/sites/fold, which answers with the same shapes as the GET endpoints, in one bundle */
  let pageSource = null;  // mount({pageEvents}): a design that plays a recorded run in the page hands its events over
  let pageLabel = null;   // mount({pageLabel}): that run's name (a string, or {title, note}); default: the made-up shops' demo
  const PAGE_DEFAULT = "This page's demo (an example run on made-up shops, played in the browser)";
  const pageTitle = () => (pageLabel == null ? PAGE_DEFAULT : typeof pageLabel === "string" ? pageLabel : pageLabel.title || PAGE_DEFAULT);
  const pageNote = () => (pageLabel && typeof pageLabel === "object" ? pageLabel.note || null : null);
  function labelPage(site) {  // the fold answers with the default name; the page knows what its run is
    if (site && site.source === "page") { site.source_label = pageTitle(); if (site.summary) site.summary.source_label = pageTitle(); }
    return site;
  }
  function pageEvents() {
    if (pageSource) { try { const e = pageSource(); return Array.isArray(e) && e.length ? e : null; } catch (_) { return null; } }
    const P = window.PG && window.PG.S;
    if (!P || !Array.isArray(P.demoEvents) || !P.demoIdx || !P.siteOrder || !P.siteOrder.length) return null;
    const evs = P.demoEvents.slice(0, P.demoIdx);
    const base = Date.now() / 1000 - (+(evs[evs.length - 1] || {}).t || 0);
    return evs.map((e) => Object.assign({}, e, { t: base + (+e.t || 0) }));
  }
  function pageHosts() {
    const evs = pageEvents(); if (!evs) return [];
    const hs = new Set();
    evs.forEach((e) => { if (e.type === "request.start") { const d = e.data || {}; let h = d.host; if (!h) { try { h = new URL(d.url).hostname; } catch (_) { h = null; } } if (h) hs.add(String(h).toLowerCase().replace(/^www\./, "")); } });
    return [...hs];
  }
  async function post(p, body) {
    const r = await fetch(p, { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(body) });
    let d = null; try { d = await r.json(); } catch (_) { /* not JSON */ }
    if (!r.ok) throw new Error((d && d.detail) || `${r.status} ${r.statusText}`);
    return d;
  }
  async function pageBundle() {
    const evs = pageEvents();
    if (!evs) throw new Error("the demo has been reset: play it again to inspect its sites");
    S.bundle = await post("/pg/sites/fold", { host: S.host, events: evs });
    return S.bundle;
  }
  function pageReqs() {
    const all = (S.bundle && S.bundle.requests.requests) || [];
    const rows = all.filter((r) => (!S.key || r.key === S.key) && (!S.route || r.route === S.route));
    return { total: rows.length, requests: rows, offset: 0 };
  }

  /* ---------------- the frame ---------------- */
  let root, dlg, body, titleEl, subEl, live;
  function build() {
    if (root) return;
    root = document.createElement("div");
    root.className = "si-root";
    root.hidden = true;
    root.innerHTML = `<div class="si-scrim" data-si-close></div>
      <div class="si-dialog" role="dialog" aria-modal="true" aria-labelledby="si-title" tabindex="-1">
        <header class="si-top">
          <div class="si-titles"><p class="si-kicker" id="si-kicker">Site inspector</p><h2 class="si-title" id="si-title">Sites</h2><p class="si-sub" id="si-sub"></p></div>
          <div class="si-actions"><button type="button" class="si-btn si-ghost" id="si-all">All sites</button>
            <button type="button" class="si-x" data-si-close aria-label="Close the site inspector" title="Close (Esc)"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>
        </header>
        <div class="si-body" id="si-body"></div>
        <p class="si-live" id="si-live" aria-live="polite"></p>
      </div>
      <div class="si-lightbox" id="si-lightbox" role="dialog" aria-modal="true" aria-labelledby="si-lb-cap" hidden>
        <figure><div class="si-lb-img"><img id="si-lb-img" alt=""></div><figcaption id="si-lb-cap"></figcaption></figure>
        <div class="si-lb-bar"><button type="button" class="si-btn" id="si-lb-prev" aria-label="Previous screenshot">‹ Previous</button>
          <button type="button" class="si-btn" id="si-lb-next" aria-label="Next screenshot">Next ›</button>
          <button type="button" class="si-btn" id="si-lb-close">Close</button></div>
      </div>`;
    document.body.appendChild(root);
    dlg = root.querySelector(".si-dialog");
    body = root.querySelector("#si-body");
    titleEl = root.querySelector("#si-title");
    subEl = root.querySelector("#si-sub");
    live = root.querySelector("#si-live");
    root.addEventListener("click", onClick);
    root.addEventListener("change", onChange);
    // keys go through the document while it is open: Esc and Tab still work when a redraw inside the overlay took
    // the focus away (it then sits on <body>), and the design's own Esc handlers do not see an Esc meant for it
    document.addEventListener("keydown", (e) => { if (S.open) onKey(e); }, true);
    root.querySelector("#si-lb-close").addEventListener("click", closeLightbox);
    root.querySelector("#si-lb-prev").addEventListener("click", () => stepLightbox(-1));
    root.querySelector("#si-lb-next").addEventListener("click", () => stepLightbox(1));
  }

  function show() {
    build();
    if (!S.open) {
      S.ret = document.activeElement;
      const hk = S.ret && S.ret.closest && S.ret.closest("[data-si-target], [data-site]");
      const box = hk && hk.parentElement && hk.parentElement.closest("[id]");
      S.retInfo = hk ? { label: hk.getAttribute("aria-label"), box: box ? box.id : null } : null;
      S.open = true;
      root.hidden = false;
      document.documentElement.classList.add("si-lock");
      if (!S.pushed) { try { history.pushState({ siteInspector: true }, ""); S.pushed = true; } catch (_) { /* file:// */ } }
      requestAnimationFrame(() => (root.querySelector(".si-x") || dlg).focus());
    }
  }

  function close(fromPop) {
    if (!S.open) return;
    S.open = false; S.gen++;
    clearInterval(S.timer); S.timer = 0;
    closeLightbox(true);
    root.hidden = true;
    document.documentElement.classList.remove("si-lock");
    const host = S.host;
    if (S.pushed && !fromPop) { S.pushed = false; try { history.back(); } catch (_) { /* ignore */ } }
    S.pushed = false;
    let r = S.ret; S.ret = null;
    if ((!r || !document.contains(r)) && S.retInfo) { decorate(); r = successor(S.retInfo); }
    // a running demo redraws the site lists several times a second: for two seconds, a redraw that drops the focus
    // gives it back to the same site's new element (decorate() runs after every redraw)
    S.refocus = S.retInfo ? Object.assign({ until: Date.now() + 2000 }, S.retInfo) : null;
    S.retInfo = null;
    if (r && document.contains(r) && r.focus) r.focus();
    document.dispatchEvent(new CustomEvent("siteinspector:close", { detail: { host } }));
  }
  window.addEventListener("popstate", () => { if (S.open && S.pushed) { S.pushed = false; close(true); } });

  function say(t) { if (live) live.textContent = t; }

  /* ---------------- index: every site ---------------- */
  async function openIndex() {
    show();
    S.index = true; S.host = null; S.site = null;
    const g = ++S.gen;
    root.querySelector("#si-kicker").textContent = "Site inspector";
    titleEl.textContent = "Every site";
    subEl.textContent = "Pick a site to see its keys, requests, parser builds and screenshots.";
    root.querySelector("#si-all").hidden = true;
    body.innerHTML = `<p class="si-loading">Loading the sites…</p>`;
    let d;
    try { d = await api("/pg/sites"); } catch (e) { if (g === S.gen) body.innerHTML = `<p class="si-err">The sites could not be loaded: ${esc(e.message)}</p>`; return; }
    const evs = pageEvents();
    if (evs) { try { const pd = await post("/pg/sites/fold", { events: evs }); d.sites = (pd.sites || []).map(labelPage).concat(d.sites || []); d.sources = Object.assign({ page: pageTitle() }, d.sources); } catch (_) { /* the server's sites still show */ } }
    if (g !== S.gen) return;
    const groups = {};
    (d.sites || []).forEach((s) => (groups[s.source] = groups[s.source] || []).push(s));
    const order = ["page", "run", "live", "recorded"].filter((x) => groups[x]);
    const note = d.recorded && d.recorded.note ? `<p class="si-note">${esc(d.recorded.note)}</p>` : "";
    body.innerHTML = order.length ? order.map((src) => `<section class="si-sec"><h3 class="si-h3">${esc((d.sources || {})[src] || src)}</h3>
      ${src === "recorded" ? `<p class="si-note">Real sites, as recorded: the October autoparser demo (parsers written by a coding agent; every request, check and screenshot stored) and the 18 December run of sites with several page types and templates (eBay, kleinanzeigen.de).</p>` : ""}
      <ul class="si-sites">${groups[src].map((s) => `<li><button type="button" class="si-siterow" data-si-host="${esc(s.host)}" data-si-source="${esc(s.source)}">
        <span class="si-sr-h">${esc(s.host)}</span>${stateChip(s.state)}
        ${leftOutLines(s.left_out).length ? `<span class="si-sr-lo">${esc(leftOutLines(s.left_out).join(" · "))}</span>` : ""}
        <span class="si-sr-m">${s.source === "recorded" && /18 Dec/.test(s.source_label || "") ? "several structures · " : ""}${esc(s.page_types.map(typeName).join(", "))} · ${s.keys > 1 ? `${fmt(s.keys)} keys · ` : ""}${fmt(s.requests)} requests · Laya ${fmt(s.laya_calls)} · parser ${fmt(s.parser_calls)} · ${fmt(s.checks)} checks · ${esc(s.laya_saved_pct)}% Laya calls saved</span></button></li>`).join("")}</ul></section>`).join("") + (order.includes("recorded") ? note : "")
      : `<p class="si-empty">No sites yet. Run some URLs (or the demo) and they appear here.</p>`;
    say(`${(d.sites || []).length} sites`);
  }

  /* ---------------- one site ---------------- */
  async function open(host, opts) {
    opts = opts || {};
    if (!host) return openIndex();
    show();
    S.index = false;
    host = String(host).toLowerCase().replace(/^www\./, "");
    const same = S.host === host && (!opts.source || opts.source === S.source);
    S.host = host; S.source = opts.source || (same ? S.source : null);
    if (!opts.source && !same && pageHosts().includes(host)) S.source = "page";
    S.tab = opts.tab || (opts.request ? "requests" : same ? S.tab : "requests");
    if (!same) { S.key = ""; S.route = ""; S.rid = null; S.reqs = null; S.build = null; S.shots = null; S.buildKey = null; S.diff = 0; }
    if (opts.key) { S.key = opts.key; S.buildKey = opts.key; }
    if (opts.request != null) S.rid = String(opts.request);
    root.querySelector("#si-all").hidden = false;
    root.querySelector("#si-kicker").textContent = "Site inspector";
    titleEl.textContent = host;
    subEl.textContent = "Loading…";
    body.innerHTML = `<p class="si-loading">Loading ${esc(host)}…</p>`;
    document.dispatchEvent(new CustomEvent("siteinspector:open", { detail: { host } }));
    await loadSite();
    clearInterval(S.timer);
    S.timer = setInterval(refresh, 3000);
  }

  async function loadSite() {
    const g = ++S.gen;
    let d;
    try { d = S.source === "page" ? labelPage((await pageBundle()).site) : await api(`/pg/sites/${q(S.host)}${srcQ() ? "?" + srcQ() : ""}`); }
    catch (e) { if (g === S.gen) { subEl.textContent = ""; body.innerHTML = `<p class="si-err">${esc(e.message)}</p><p><button type="button" class="si-btn" data-si-index>See every site</button></p>`; } return; }
    if (g !== S.gen) return;
    S.site = d; S.source = d.source;
    renderSite();
    await loadTab();
  }

  async function refresh() {
    if (!S.open || S.index || !S.site || S.source === "recorded" || document.hidden) return;
    if (!root.querySelector("#si-lightbox").hidden) return;
    if (S.source === "page") {
      const P = window.PG && window.PG.S;
      if (!pageSource && (!P || !P.demo || P.paused)) return;  // the demo is not moving: nothing new
      try {
        const b = await pageBundle();
        if (!S.open || b.host !== S.host) return;
        S.site = labelPage(b.site); renderHeader();
        if (S.tab === "requests") { S.reqs = pageReqs(); renderReqTable(true); }
      } catch (_) { /* the next tick tries again */ }
      return;
    }
    try {
      const d = await api(`/pg/sites/${q(S.host)}?${srcQ()}`);
      if (!S.open || d.host !== S.host) return;
      const grew = !S.site || d.summary.requests !== S.site.summary.requests;
      S.site = d; renderHeader();
      if (grew && S.tab === "requests") { const r = await api(reqUrl()); if (S.open && S.tab === "requests") { S.reqs = r; renderReqTable(true); } }
    } catch (_) { /* the next tick tries again */ }
  }

  function renderSite() {
    const d = S.site;
    subEl.innerHTML = `${esc(d.source_label)}${d.sources && d.sources.length > 1 ? ` · <span class="si-srcsw">${d.sources.map((x) => `<button type="button" class="si-link${x === d.source ? " on" : ""}" data-si-src="${esc(x)}" aria-pressed="${x === d.source}">${esc(x === "run" ? "this run" : x)}</button>`).join(" ")}</span>` : ""}`;
    body.innerHTML = `<section class="si-head" id="si-head" aria-label="Keys of ${esc(d.host)}"></section>
      <div class="si-tabs" role="tablist" aria-label="Site views">${TABS.map(([id, t]) => `<button type="button" role="tab" class="si-tab" id="si-tab-${id}" aria-controls="si-panel" aria-selected="${S.tab === id}" tabindex="${S.tab === id ? 0 : -1}" data-si-tab="${id}">${t}${id === "shots" && d.n_shots ? ` <span class="si-count">${d.n_shots}</span>` : ""}</button>`).join("")}</div>
      <section class="si-panel" id="si-panel" role="tabpanel" aria-labelledby="si-tab-${S.tab}" tabindex="-1"></section>`;
    renderHeader();
  }

  function ladder(k) {
    const L = (k.k_ladder && k.k_ladder.length ? k.k_ladder : [10, 25, 50, 100, 200]);
    return `<span class="si-ladder" role="img" aria-label="K ${esc(k.k == null ? "not set" : k.k)} on the ladder ${esc(L.join(", "))}">${L.map((r) => `<i class="${+r === +k.k ? "on" : ""}">${esc(r)}</i>`).join("")}</span>`;
  }

  function renderHeader() {
    const d = S.site, el = root.querySelector("#si-head"); if (!el) return;
    const s = d.summary;
    const line = (d.keys || []).map((k) => `<span class="si-kl">${esc(typeName(k.page_type))}${k.template ? ` <span class="si-mut">(${esc(tplName(k.template))})</span>` : ""}</span>`).join(`<span class="si-sep"> · </span>`);
    const lo = s.left_out, lol = leftOutLines(lo);
    const rec = lo && lo.requests && lo.recorded ? ` As recorded: ${fmt(lo.recorded.requests)} requests, Laya ${fmt(lo.recorded.laya)}, parser ${fmt(lo.recorded.parser)}, ${fmt(lo.recorded.checks)} check${lo.recorded.checks === 1 ? "" : "s"}; the counts below are the ${fmt(s.requests)} shown.` : "";
    const rn = d.run_notes || null, lat = rn && rn.latency;
    const notes = [];
    if (d.source === "page" && pageNote()) notes.push(pageNote());
    if (rn && rn.pattern) notes.push(`URL pattern: ${rn.pattern}.`);
    if (lat && lat.replayed) notes.push(`Latency: ${lat.note}.${(lat.measured || []).length ? ` Measured${lat.on ? " on " + lat.on : ""}: ${lat.measured.map((x) => `${x.step} ${+x.ms < 100 ? (+x.ms).toFixed(1) : fmt(x.ms)} ms`).join(", ")}.` : ""}`);
    el.innerHTML = `${(d.keys || []).length ? `<p class="si-keyline"><b>${esc(d.host)}:</b> ${line}</p>` : ""}${notes.map((n) => `<p class="si-runnote">${esc(n)}</p>`).join("")}${lol.length ? `<p class="si-leftout">${esc(lol.join(". "))}.${esc(rec)}</p>` : ""}<dl class="si-tiles">
        <div><dt>Requests</dt><dd>${fmt(s.requests)}</dd></div>
        <div><dt>Laya calls</dt><dd>${fmt(s.laya_calls)}</dd></div>
        <div><dt>Parser calls</dt><dd>${fmt(s.parser_calls)}</dd></div>
        <div><dt>Checks</dt><dd>${fmt(s.checks)}</dd></div>
        <div class="hl"><dt>Laya calls saved</dt><dd>${esc(s.laya_saved_pct)}%</dd></div>
        <div><dt>Writer cost</dt><dd>${money(s.writer_cost_usd, s.writer_metered)}</dd></div></dl>
      <div class="si-tablewrap"><table class="si-table si-keys"><caption class="si-cap">${d.keys.length} key${d.keys.length === 1 ? "" : "s"}: a key is the site, the page type and the URL pattern${d.keys.some((k) => k.template) ? " (and the template)" : ""}; each key gets its own parser</caption>
        <thead><tr><th scope="col">Page type</th><th scope="col">URL pattern</th><th scope="col">Template</th><th scope="col">State</th><th scope="col">K</th><th scope="col" class="n">Laya</th><th scope="col" class="n">Parser</th><th scope="col" class="n">Checks</th><th scope="col" class="n">Laya saved</th><th scope="col" class="n">Writer cost</th><th scope="col">Parser</th></tr></thead>
        <tbody>${d.keys.map((k) => `<tr><td>${esc(typeName(k.page_type))}</td><td><code>${esc(k.pattern)}</code>${rn && rn.pattern && k.pattern === "/*" ? ` <span class="si-mut">whole site</span>` : ""}</td><td>${k.template ? esc(tplName(k.template)) : `<span class="si-mut">one per pattern</span>`}</td>
          <td>${stateChip(k.state)}${!k.parser_version && k.last_job_status === "failed" ? ` <span class="si-state s-rejected" title="The last writer job was not accepted: see the Parser build tab">build rejected</span>` : ""}</td><td>${k.parser_version ? ladder(k) : `<span class="si-mut" title="K counts the requests between two checks of a parser">no parser</span>`}</td><td class="n">${fmt(k.n_laya)}</td><td class="n">${fmt(k.n_parser)}</td><td class="n">${fmt(k.n_checks)}</td><td class="n">${esc(k.laya_saved_pct)}%</td><td class="n">${money(k.writer_cost_usd, k.writer_metered)}</td>
          <td>${k.parser_version ? "v" + esc(k.parser_version) : `<span class="si-mut">none</span>`}${k.job ? ` <span class="si-mut">· writer running</span>` : ""}</td></tr>
          ${k.note || k.type_source || k.split_from || k.resolution_counts ? `<tr class="si-noterow"><td colspan="11"><span class="si-mut">${[k.type_source ? `page type from ${esc(k.type_source)}` : "", k.split_from ? `split from <code>${esc(k.split_from)}</code>` : "", resCounts(k.resolution_counts), k.n_guarded ? `${esc(k.n_guarded)} outside the template (Laya served)` : "", k.n_mismatch ? `${esc(k.n_mismatch)} page type mismatches` : "", esc(k.note || "")].filter(Boolean).join(" · ")}</span></td></tr>` : ""}`).join("")}</tbody></table></div>
      ${d.keys.some((k) => /fake-writer/.test(k.writer_model || "")) ? `<p class="si-note">Writer: this run's parsers come from the test suites' writer (no model call; it reads the title only), so they show how keys and routing work, not parser quality. The October sites' parsers were written by a coding agent.</p>`
        : d.keys.some((k) => k.writer_metered === false) ? `<p class="si-note">Writer cost: this run's parsers were written by a coding agent on a subscription, so no cost was metered per job.</p>` : ""}`;
  }

  function leftOutLines(lo) {
    if (!lo) return [];
    const out = [];
    if (lo.requests && lo.recorded) out.push(`${fmt(lo.requests)} of ${fmt(lo.recorded.requests)} requests not shown: they contain personal data`);
    else if (lo.requests) out.push(`${fmt(lo.requests)} requests not shown: they contain personal data`);
    if (lo.shots) out.push(`${fmt(lo.shots)} screenshot${lo.shots === 1 ? "" : "s"} not shown (personal data)`);
    return out;
  }
  function resCounts(rc) {
    if (!rc || typeof rc !== "object") return "";
    const parts = Object.entries(rc).filter(([, n]) => +n > 0).map(([k, n]) => `${esc({ pattern: "URL pattern", signature: "structure", url_hint: "URL words", router: "router", new: "new key" }[k] || k)} ${fmt(n)}`);
    return parts.length ? `requests resolved by ${parts.join(", ")}` : "";
  }
  function setTab(id, focus) {
    S.tab = id;
    root.querySelectorAll(".si-tab").forEach((b) => { const on = b.dataset.siTab === id; b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; if (on && focus) b.focus(); });
    const p = root.querySelector("#si-panel"); if (p) p.setAttribute("aria-labelledby", "si-tab-" + id);
    loadTab();
  }

  async function loadTab() {
    const p = root.querySelector("#si-panel"); if (!p) return;
    const g = S.gen, pg = S.source === "page" && S.bundle;
    if (S.tab === "requests") {
      const tb = p.querySelector("#si-reqbody");
      if (!S.reqs) { if (tb) tb.innerHTML = `<tr><td colspan="8" class="si-loading">Loading the requests…</td></tr>`; else p.innerHTML = `<p class="si-loading">Loading the requests…</p>`; }
      try { S.reqs = pg ? pageReqs() : await api(reqUrl()); } catch (e) { if (g === S.gen) p.innerHTML = `<p class="si-err">${esc(e.message)}</p>`; return; }
      if (g !== S.gen || S.tab !== "requests") return;
      renderRequests();
    } else if (S.tab === "build") {
      p.innerHTML = `<p class="si-loading">Loading the parser builds…</p>`;
      try { S.build = pg ? S.bundle.build : await api(`/pg/sites/${q(S.host)}/build?${srcQ()}`); } catch (e) { if (g === S.gen) p.innerHTML = `<p class="si-err">${esc(e.message)}</p>`; return; }
      if (g !== S.gen || S.tab !== "build") return;
      renderBuild();
    } else {
      p.innerHTML = `<p class="si-loading">Loading the screenshots…</p>`;
      try { S.shots = pg ? S.bundle.shots : await api(`/pg/sites/${q(S.host)}/shots?${srcQ()}`); } catch (e) { if (g === S.gen) p.innerHTML = `<p class="si-err">${esc(e.message)}</p>`; return; }
      if (g !== S.gen || S.tab !== "shots") return;
      renderShots();
    }
  }

  /* ---------------- requests ---------------- */
  function foundCol() { return (S.site && (S.site.keys || []).some((k) => k.resolution_counts)) || ((S.reqs && S.reqs.requests) || []).some((r) => r.chosen_by); }
  function reqUrl() {
    return `/pg/sites/${q(S.host)}/requests?${srcQ()}&limit=500&recent=1${S.key ? "&key=" + q(S.key) : ""}${S.route ? "&route=" + q(S.route) : ""}`;
  }
  function renderRequests() {
    const p = root.querySelector("#si-panel"), d = S.site;
    const keys = d.keys || [];
    p.innerHTML = `<div class="si-filters" role="group" aria-label="Filter the requests">
        <span class="si-seg" role="radiogroup" aria-label="Route">${[["", "All"], ["laya", "Laya"], ["parser", "Parser"], ["both", "Parser + Laya check"]].map(([v, t]) => `<button type="button" role="radio" class="si-segb${S.route === v ? " on" : ""}" aria-checked="${S.route === v}" data-si-route="${v}">${v ? `<i class="si-dot r-${v}"></i>` : ""}${t}</button>`).join("")}</span>
        ${keys.length > 1 ? `<label class="si-sel">Key <select id="si-keysel"><option value="">All ${keys.length} keys</option>${keys.map((k) => `<option value="${esc(k.key)}"${S.key === k.key ? " selected" : ""}>${esc(keyLabel(k))}</option>`).join("")}</select></label>` : ""}
        <span class="si-count-l" id="si-reqcount"></span></div>
      <div class="si-split${S.rid ? " has-detail" : ""}" id="si-split">
        <div class="si-list"><div class="si-tablewrap si-scrolly" id="si-reqwrap"><table class="si-table si-reqs"><thead><tr><th scope="col" class="n">#</th><th scope="col">Time</th><th scope="col">URL</th><th scope="col">Route</th>${keys.length > 1 ? `<th scope="col" class="c-x">Key</th>` : ""}${foundCol() ? `<th scope="col" class="c-x">Found by</th>` : ""}<th scope="col" class="n c-x">Fields</th><th scope="col" class="n c-x">${S.site && S.site.run_notes && S.site.run_notes.latency && S.site.run_notes.latency.replayed ? `<span title="Laya's and the router's answers were replayed from recordings: replay times, not model times">Latency (replay)</span>` : "Latency"}</th><th scope="col" class="n c-x">Check</th></tr></thead><tbody id="si-reqbody"></tbody></table></div></div>
        <div class="si-detail" id="si-detail" aria-live="off"></div></div>`;
    renderReqTable(false);
    if (S.rid) showRequest(S.rid, false); else root.querySelector("#si-detail").innerHTML = `<p class="si-empty">Pick a request to see the response it got, Laya and the parser field by field, the router's decision and the page.</p>`;
  }
  function renderReqTable(keepScroll) {
    const tb = root.querySelector("#si-reqbody"); if (!tb) return;
    const wrap = root.querySelector("#si-reqwrap"), top = wrap ? wrap.scrollTop : 0;
    const d = S.reqs || { requests: [], total: 0 }, multi = (S.site.keys || []).length > 1, found = foundCol();
    const keyOf = Object.fromEntries((S.site.keys || []).map((k) => [k.key, k]));
    const rows = d.requests || [];
    const n0 = d.first_no || 1;
    tb.innerHTML = rows.length ? rows.map((r, i) => `<tr class="${String(r.id) === String(S.rid) ? "sel" : ""}" data-si-rid="${esc(r.id)}" data-si-no="${i + n0}">
        <td class="n">${i + n0}</td><td>${esc(tm(r.ts))}</td>
        <td class="si-url"><button type="button" class="si-rowbtn" data-si-rid="${esc(r.id)}" title="${esc(r.url)}" aria-label="Request ${i + 1}: ${esc(ROUTE[r.route] || r.route || "pending")}, ${esc(path(r.url))}">${esc(path(r.url))}</button></td>
        <td>${routeChip(r.route)}${r.mismatch ? ` <span class="si-flag-s" title="Page type mismatch: looks like ${esc(typeName(r.mismatch))}">type?</span>` : ""}${r.guard_ok === 0 || r.guard_ok === false ? ` <span class="si-flag-s" title="Outside the template: Laya served">guard</span>` : ""}</td>${multi ? `<td class="c-x">${esc(keyOf[r.key] ? keyLabel(keyOf[r.key]) : r.key)}</td>` : ""}${found ? `<td class="c-x">${r.chosen_by ? esc(FOUND[r.chosen_by] || r.chosen_by) + (r.similarity != null ? ` <span class="si-mut">${(+r.similarity).toFixed(2)}</span>` : "") : `<span class="si-mut">–</span>`}</td>` : ""}
        <td class="n c-x">${r.fields_total ? `${r.fields_filled}/${r.fields_total}` : "–"}</td><td class="n c-x">${ms(r.ms)}</td>
        <td class="n c-x">${r.overlap == null ? "" : `<span class="${+r.overlap < 0.8 ? "si-bad" : "si-ok"}">${(+r.overlap).toFixed(2)}</span>`}</td></tr>`).join("")
      : `<tr><td colspan="${7 + (multi ? 1 : 0) + (found ? 1 : 0)}" class="si-empty">No requests${S.route ? " on this route" : ""} yet.</td></tr>`;
    const c = root.querySelector("#si-reqcount");
    if (c) c.textContent = `${fmt(d.total)} request${d.total === 1 ? "" : "s"}${rows.length < d.total ? `, the last ${fmt(rows.length)} shown` : ""}`;
    if (keepScroll && wrap) wrap.scrollTop = top;
  }

  async function showRequest(rid, scroll) {
    S.rid = String(rid);
    const det = root.querySelector("#si-detail"); if (!det) return;
    root.querySelectorAll("#si-reqbody tr").forEach((tr) => tr.classList.toggle("sel", tr.dataset.siRid === S.rid));
    root.querySelector("#si-split").classList.add("has-detail");
    det.innerHTML = `<p class="si-loading">Loading request ${esc(rid)}…</p>`;
    const g = S.gen;
    let d;
    try {
      if (S.source === "page") { d = S.bundle && S.bundle.details[String(rid)]; if (!d) throw new Error("this request is not in the demo's events any more"); }
      else d = await api(`/pg/requests/${q(rid)}${S.source && S.source !== "run" ? "?" + srcQ() : ""}`);
    }
    catch (e) { if (g === S.gen) det.innerHTML = `<p class="si-err">${esc(e.message)}</p>`; return; }
    if (g !== S.gen || S.rid !== String(rid)) return;
    det.innerHTML = requestHTML(d);
    if (scroll !== false) {
      const back = det.querySelector(".si-back");
      if (back && getComputedStyle(back).display !== "none") back.focus(); else det.querySelector("h3")?.focus();
      det.scrollIntoView({ block: "nearest" });
    }
    say(`Request ${d.request.id} shown`);
  }

  function requestHTML(d) {
    const r = d.request;
    const kv = [["Route", routeChip(r.route)], ["Time", esc(dt(r.ts))], ["Latency", `${ms(r.ms)}${r.fetch_ms != null ? ` <span class="si-mut">(fetch ${ms(r.fetch_ms)}${r.laya_ms != null ? `, Laya ${ms(r.laya_ms)}` : ""}${r.parser_ms != null ? `, parser ${ms(r.parser_ms)}` : ""})</span>` : ""}${S.site && S.site.run_notes && S.site.run_notes.latency && S.site.run_notes.latency.replayed ? ` <span class="si-mut">replay time, not model time</span>` : ""}`],
      ["Fields filled", r.fields_total ? `${r.fields_filled} of ${r.fields_total} in the response` : "–"], ["K at the time", esc(r.k == null ? "–" : r.k)],
      ["Page from", esc({ live: "fetched live", replay: "the stored page", request: "sent with the request", endpoint: "the site's backend API", cache: "the cache" }[r.fetch_source] || r.fetch_source || "–") + (r.credits ? ` · ${esc(r.credits)} credit${r.credits > 1 ? "s" : ""}` : "")],
      ["Parser", r.parser_version ? "v" + esc(r.parser_version) : "–"], ["Status", esc(r.status || "–") + (r.error ? ` · ${esc(r.error)}` : "")]];
    let h = `<button type="button" class="si-btn si-ghost si-back" data-si-back>‹ All requests</button>
      <h3 class="si-h3" tabindex="-1">Request ${S.rowNo ? `${S.rowNo} <span class="si-mut">· id ${esc(String(r.id).replace(/^run:/, "").replace(/^.*:/, ""))}</span>` : esc(String(r.id).replace(/^run:/, "").replace(/^.*:/, ""))}</h3>
      <p class="si-urlfull">${esc(r.url)}</p><p class="si-why">${esc(d.route_why || "")}</p>
      <dl class="si-kv">${kv.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join("")}</dl>`;
    // Laya vs parser
    const fields = d.fields || [];
    const anyL = fields.some((f) => f.laya_ran), anyP = fields.some((f) => f.parser_ran);
    h += `<h4 class="si-h4">Laya and the parser, field by field${d.check ? ` · check overlap <b class="${+d.check.overlap < 0.8 ? "si-bad" : "si-ok"}">${(+d.check.overlap).toFixed(2)}</b>` : ""}</h4>
      <div class="si-tablewrap"><table class="si-table si-fields"><thead><tr><th scope="col">Field</th>${anyL ? `<th scope="col">Laya</th><th scope="col" class="n">Confidence</th>` : ""}${anyP ? `<th scope="col">Parser</th><th scope="col">Parser source</th>` : ""}<th scope="col">Result</th></tr></thead><tbody>${fields.map((f) => {
        const res = f.agree === true ? `<span class="si-ok">✓ agree</span>` : f.agree === false ? `<span class="si-bad">✗ disagree</span>` : f.check ? `<span class="si-mut">${esc(f.check)}</span>` : f.missing ? `<span class="si-bad">missing</span>` : !anyL ? `<span class="si-mut">parser only</span>` : !anyP ? `<span class="si-mut">Laya only</span>` : `<span class="si-mut">${f.skipped ? "not judged: " + esc(f.skipped) : "–"}</span>`;
        return `<tr><th scope="row">${esc(f.name)}</th>${anyL ? `<td class="v">${f.laya_ran ? val(f.laya) : `<span class="si-mut">did not run</span>`}</td><td class="n">${conf(f.laya_conf)}</td>` : ""}${anyP ? `<td class="v">${val(f.parser)}</td><td class="v"><code class="si-src">${esc(short(f.parser_source || "", 60))}</code></td>` : ""}<td>${res}</td></tr>`;
      }).join("")}</tbody></table></div>
      ${!anyL ? `<p class="si-note">Laya did not run on this request: the parser answered alone (the next check comes at the K-th request).</p>` : ""}`;
    // response JSON
    h += `<h4 class="si-h4">The response, exactly as returned</h4><p class="si-note">${esc(d.response_note || "")}</p>
      <pre class="si-json" tabindex="0" aria-label="Response JSON">${jsonPre(d.response)}</pre>`;
    // router
    h += `<h4 class="si-h4">The router's decision</h4>` + (d.router ? routerHTML(d.router) : `<p class="si-note">${esc(d.router_note || "not recorded")}</p>`);
    // key choice (with lane P's templates: the resolution step, the structure match and its guard, any mismatch)
    const kc = d.key_choice || {}, rs = kc.resolution || null;
    const sim = rs && rs.similarity != null ? `${(+rs.similarity).toFixed(2)}${rs.threshold != null ? ` (a parser needs ${(+rs.threshold).toFixed(2)})` : ""}` : null;
    const guard = rs && rs.guard ? (rs.guard.ok === false ? `<span class="si-bad">blocked: ${esc(rs.guard.reason || "outside the template")}; Laya served</span>` : `<span class="si-ok">passed</span>`) : null;
    const mm = kc.mismatch;
    h += `<h4 class="si-h4">How the key was chosen</h4>
      ${kc.chosen_by_text ? `<p class="si-why">Chosen by <b>${esc(kc.chosen_by_text)}</b>${kc.type_from_text ? `; the page type came from ${esc(kc.type_from_text)}` : ""}.</p>` : `<p class="si-why">${esc(kc.why || "")}</p>`}
      <dl class="si-kv"><div class="wide"><dt>Key</dt><dd><code>${esc(kc.key)}</code></dd></div><div><dt>Page type</dt><dd>${esc(typeName(kc.page_type))}</dd></div><div><dt>URL pattern</dt><dd><code>${esc(kc.pattern)}</code>${S.site && S.site.run_notes && S.site.run_notes.pattern && kc.pattern === "/*" ? ` <span class="si-mut">whole site, keyed by host on purpose</span>` : ""}</dd></div>${kc.template ? `<div><dt>Template</dt><dd><code>${esc(kc.template)}</code></dd></div>` : ""}
        ${sim ? `<div><dt>Structure match</dt><dd>${esc(sim)}</dd></div>` : ""}${guard ? `<div${rs.guard.ok === false ? ' class="wide"' : ""}><dt>Template guard</dt><dd>${guard}</dd></div>` : ""}
        ${rs && rs.runner_up ? `<div class="wide"><dt>Runner-up</dt><dd><code>${esc(rs.runner_up.key)}</code>${rs.runner_up.similarity != null ? ` · ${(+rs.runner_up.similarity).toFixed(2)}` : ""}</dd></div>` : ""}
        ${rs && rs.candidates != null ? `<div><dt>Candidates scored</dt><dd>${fmt(rs.candidates)}</dd></div>` : ""}
        ${rs && rs.url_hint ? `<div><dt>URL words</dt><dd>${esc(typeName(rs.url_hint.page_type))}${rs.url_hint.words ? ` (${esc([].concat(rs.url_hint.words).join(", "))})` : ""}</dd></div>` : ""}</dl>
      ${kc.chosen_by_text ? `<p class="si-note">${esc(kc.why || "")}</p>` : ""}
      ${mm ? `<p class="si-flag">Page type mismatch: the caller said ${esc(typeName(mm.given))}, the page looks like ${esc(typeName(mm.looks_like))} (by ${esc(mm.by || "?")}${mm.score != null ? ", " + (+mm.score).toFixed(2) : ""}). Laya answered it; it went on no stack.</p>` : ""}
      ${rs || kc.extra ? `<details class="si-more"><summary>The key's resolution data</summary><pre class="si-json small" tabindex="0">${jsonPre(Object.assign({}, rs ? { resolution: rs } : {}, kc.extra ? { fields: kc.extra } : {}))}</pre></details>` : ""}`;
    // screenshot
    h += `<h4 class="si-h4">The page</h4>` + (d.screenshot ? `<div class="si-thumbs">${[...(d.screenshot.plain || []), ...(d.screenshot.outlined || [])].slice(0, 4).map((u, i) => shotBtn(u, `Page ${d.screenshot.letter || ""}${(d.screenshot.outlined || []).includes(u) ? ", the parser's elements outlined" : ""} · ${path(d.screenshot.page_url)}`, i)).join("")}</div>` : `<p class="si-note">${esc(d.screenshot_note || "no screenshot of this page")}</p>`);
    // options
    h += `<h4 class="si-h4">Laya's options per field</h4>` + (d.options && Object.keys(d.options).length ? optionsHTML(d.options) : `<p class="si-note">${esc(d.options_note || "not recorded")}</p>`);
    return h;
  }
  function conf(c) {
    if (c == null || isNaN(+c)) return `<span class="si-mut">–</span>`;
    const v = Math.max(0, Math.min(1, +c));
    return `<span class="si-conf${v < 0.6 ? " low" : ""}"><span class="t"><i style="width:${(v * 100).toFixed(0)}%"></i></span>${v.toFixed(2)}</span>`;
  }
  function routerHTML(r) {
    const sc = Object.entries(r.scores || {}).sort((a, b) => b[1] - a[1]).slice(0, 5);
    return `<p class="si-why">${r.used === false ? "The router was off: the page type was given." : `The router read the page as <b>${esc(typeName(r.pick || r.page_type))}</b>${r.confidence != null ? ` (confidence ${(+r.confidence).toFixed(3)})` : ""}${r.ms != null ? ` in ${ms(r.ms)}` : ""}.${r.note ? ` <span class="si-mut">(${esc(r.note)})</span>` : ""}`}</p>
      ${sc.length ? `<p class="si-note">Its score for each page type (top 5):</p><ul class="si-bars">${sc.map(([k, v]) => `<li><span class="l">${esc(typeName(k))}</span><span class="t"><i style="width:${Math.max(0.5, 100 * v).toFixed(1)}%"></i></span><span class="n">${(+v).toFixed(3)}</span></li>`).join("")}</ul>` : ""}`;
  }
  function optionsHTML(o) {
    return `<div class="si-opts">${Object.entries(o).map(([f, opts]) => `<details class="si-opt"><summary><b>${esc(f)}</b> <span class="si-mut">${opts.length} option${opts.length === 1 ? "" : "s"}${opts[0] ? ": " + esc(short(opts[0].value == null ? "empty" : opts[0].value, 50)) : ""}</span></summary>
      <ol>${opts.map((x) => `<li><span class="v">${val(x.value, 120)}</span><span class="n">${x.score == null ? "" : (+x.score).toFixed(3)}</span></li>`).join("")}</ol></details>`).join("")}</div>`;
  }

  /* ---------------- parser build ---------------- */
  function renderBuild() {
    const p = root.querySelector("#si-panel"), B = (S.build && S.build.keys) || [];
    if (!B.length) { p.innerHTML = `<p class="si-empty">No keys yet.</p>`; return; }
    if (!S.buildKey || !B.some((b) => b.key === S.buildKey)) S.buildKey = B[0].key;
    const b = B.find((x) => x.key === S.buildKey);
    const kobj = (S.site.keys || []).find((k) => k.key === b.key) || {};
    let h = B.length > 1 ? `<div class="si-filters"><label class="si-sel">Key <select id="si-buildkey">${B.map((x) => { const k = (S.site.keys || []).find((y) => y.key === x.key) || { page_type: x.key.split("|")[1], pattern: x.key.split("|")[2] }; return `<option value="${esc(x.key)}"${x.key === b.key ? " selected" : ""}>${esc(keyLabel(k))}</option>`; }).join("")}</select></label></div>` : "";
    // samples
    const N = b.n_learn || kobj.n_learn, used = (b.jobs.find((j) => j.n_samples) || {}).n_samples;
    h += `<section class="si-sec"><h3 class="si-h3">The sample stack</h3><p class="si-note">The pages Laya read and kept, with its answers: the parser writer gets them to write the parser and every one of them checks it${N ? `; the writer starts at ${N} samples` : ""}${used ? `; the first job got ${used}` : ""}.</p>
      ${b.samples.length ? `<details class="si-more"><summary>${fmt(b.samples.length)} sample page${b.samples.length === 1 ? "" : "s"}</summary><ol class="si-samples">${b.samples.slice(0, 200).map((s) => `<li><button type="button" class="si-link" data-si-goreq="${esc(s.request_id)}">${esc(short(path(s.url), 90))}</button> <span class="si-mut">${esc(tm(s.ts))}</span></li>`).join("")}</ol></details>` : `<p class="si-empty">No samples stored.</p>`}</section>`;
    // the template (lane P): how alike the site's other templates are, and what sets this one apart
    const ti = kobj.template_info;
    if (ti) {
      h += `<section class="si-sec"><h3 class="si-h3">The template${kobj.template ? ` (${esc(tplName(kobj.template))})` : ""}</h3>
        <p class="si-note">Every page of a key shares a structure: ${fmt(ti.summary.samples)} sample pages, ${fmt(ti.summary.tokens)} structure features seen, ${fmt(ti.summary.core)} in most pages (the core). A page that fits no template well enough gets Laya, never this parser.${resCounts(kobj.resolution_counts) ? " The site's requests found this key by: " + esc(resCounts(kobj.resolution_counts).replace(/^requests resolved by /, "")) + "." : ""}</p>
        ${ti.siblings.length ? `<h4 class="si-h4">How alike the site's other templates are</h4><ul class="si-bars">${ti.siblings.map((x) => `<li><span class="l" title="${esc(x.key)}">${esc(typeName(x.page_type))} (${esc(tplName(x.template))})</span><span class="t"><i style="width:${x.similarity == null ? 0 : Math.max(0.5, 100 * x.similarity).toFixed(1)}%"></i></span><span class="n">${x.similarity == null ? "–" : (+x.similarity).toFixed(2)}</span></li>`).join("")}</ul>
          <p class="si-note">1.00 = the same structure. Two page types on one structure (close to 1) are told apart by the site's URL words or the router; a low score keeps each parser on its own pages.</p>` : ""}
        ${ti.distinctive.length ? `<h4 class="si-h4">What sets this template apart</h4><p class="si-chips">${ti.distinctive.map((f) => `<code class="si-src" title="${esc(f.kind)} · in ${esc(f.pages)} of ${esc(ti.summary.samples)} pages">${esc(f.name)}</code>`).join(" ")}</p><p class="si-note">Core features of this template that no other template on its URL pattern has (classes, tags, data attributes).</p>` : (ti.siblings.length ? `<p class="si-note">No feature of its own: its URL pattern's other template has the same structure, so the URL words or the router decide between them.</p>` : "")}
      </section>`;
    }
    // jobs
    h += `<section class="si-sec"><h3 class="si-h3">Writer jobs</h3>${b.jobs.length ? b.jobs.map(jobHTML).join("") : `<p class="si-empty">No writer job yet: Laya answers until the stack is full.</p>`}</section>`;
    // spec, versions, diffs
    const act = b.parsers.find((x) => x.active) || b.parsers[b.parsers.length - 1];
    h += `<section class="si-sec"><h3 class="si-h3">The parser spec</h3>`;
    if (b.parsers.length) {
      h += `<p class="si-note">Versions: ${b.parsers.map((x) => `<b>v${esc(x.version)}</b>${x.active ? " (active)" : ""}${x.reason ? " · " + esc(x.reason === "create" ? "new" : x.reason) : ""}${x.agreement != null ? " · agreement " + pct(x.agreement) : ""}${x.created_ts ? " · " + esc(dt(x.created_ts)) : ""}`).join(" → ")}</p>`;
      if (act) h += `<div class="si-tablewrap"><table class="si-table si-specf"><caption class="si-cap">Parser v${esc(act.version)}: each field's sources, tried in order; Laya fills a field every source left empty</caption><thead><tr><th scope="col">Field</th><th scope="col">Sources</th></tr></thead><tbody>${act.fields.map((f) => `<tr><th scope="row">${esc(f.name)}</th><td class="v">${(f.sources || []).map((s) => `<code class="si-src">${esc(short(s, 140))}</code>`).join(`<span class="si-arrow">→</span>`)}${f.fallback === "laya" ? `<span class="si-arrow">→</span><code class="si-src laya">Laya</code>` : ""}</td></tr>`).join("")}</tbody></table></div>`;
    } else h += `<p class="si-empty">No parser yet.</p>`;
    if (b.diffs && b.diffs.length) {
      const i = Math.min(S.diff, b.diffs.length - 1), df = b.diffs[i];
      h += `<div class="si-filters"><label class="si-sel">Diff <select id="si-diffsel">${b.diffs.map((x, j) => `<option value="${j}"${j === i ? " selected" : ""}>${esc(x.from)} → ${esc(x.to)} (+${x.added} −${x.removed})</option>`).join("")}</select></label></div>
        <pre class="si-diff" tabindex="0" aria-label="Spec diff">${df.lines.map((l) => `<span class="${l.startsWith("+") && !l.startsWith("+++") ? "a" : l.startsWith("-") && !l.startsWith("---") ? "d" : l.startsWith("@@") ? "h" : ""}">${esc(l)}</span>`).join("\n")}${df.truncated ? "\n…" : ""}</pre>`;
    } else if (b.specs && b.specs.length) h += `<p class="si-note">The fields did not change between the writer's attempts and the parser${b.specs.length > 1 ? "s" : ""}: no diff to show.</p>`;
    if (b.specs && b.specs.length) h += `<details class="si-more"><summary>Full specs: ${b.specs.map((x) => esc(x.label)).join(", ")}</summary>${b.specs.map((s) => `<details class="si-more inner"><summary>${esc(s.label)}</summary><pre class="si-json small" tabindex="0">${jsonPre(s.spec)}</pre></details>`).join("")}</details>`;
    if (act && act.rollback_version) h += `<p class="si-note">Rollback: v${esc(act.rollback_version)} takes over if v${esc(act.version)} fails its first checks.</p>`;
    if (act && act.endpoint && (act.endpoint.platform || act.endpoint.validated != null)) h += `<p class="si-note">Backend: ${esc(act.endpoint.platform || "–")}${act.endpoint.validated ? ` · <span class="si-ok">recipe validated</span>${act.endpoint.agree != null ? ` (${esc(act.endpoint.agree)}/${esc(act.endpoint.judged)})` : ""}` : " · no validated recipe"}</p>`;
    if (act && act.excluded && act.excluded.length) h += `<details class="si-more"><summary>Set aside: ${act.excluded.length} page${act.excluded.length === 1 ? "" : "s"} that are not this page type</summary><ul class="si-samples">${act.excluded.map((x) => `<li>${esc(short(path(x.url), 80))} <span class="si-mut">${esc(x.why || "")}</span></li>`).join("")}</ul></details>`;
    if (b.spec_note) h += `<p class="si-note">${esc(b.spec_note)}</p>`;
    h += `</section>`;
    // K ladder
    h += `<section class="si-sec"><h3 class="si-h3">The K ladder</h3><p class="si-note">Laya re-checks the parser every K-th request. A good check moves K up a rung (fewer checks); a bad one drops it.</p>
      <p>${ladder({ k: b.k, k_ladder: b.k_ladder })} <span class="si-mut">now K ${esc(b.k == null ? "–" : b.k)}</span></p>
      ${b.k_history.length ? `<div class="si-tablewrap"><table class="si-table"><thead><tr><th scope="col">Time</th><th scope="col">Rung</th><th scope="col" class="n">Check overlap</th><th scope="col">Why</th></tr></thead><tbody>${b.k_history.map((x) => `<tr><td>${esc(tm(x.ts))}</td><td><b class="${x.to > x.frm ? "si-ok" : "si-bad"}">${esc(x.frm)} → ${esc(x.to)}</b></td><td class="n">${x.overlap == null ? "–" : (+x.overlap).toFixed(2)}</td><td>${esc(x.why || "")}</td></tr>`).join("")}</tbody></table></div>` : `<p class="si-empty">K has not moved yet.</p>`}
      <h4 class="si-h4">Checks (parser vs Laya)</h4>${b.checks.length ? `<div class="si-tablewrap"><table class="si-table"><thead><tr><th scope="col">Time</th><th scope="col">Request</th><th scope="col" class="n">Overlap</th><th scope="col">Parser</th><th scope="col">Fields off</th></tr></thead><tbody>${b.checks.map((c) => `<tr><td>${esc(tm(c.ts))}</td><td>${c.request_id != null ? `<button type="button" class="si-link" data-si-goreq="${esc(c.request_id)}">open</button>` : "–"}</td><td class="n"><span class="${+c.overlap < 0.8 ? "si-bad" : "si-ok"}">${c.overlap == null ? "–" : (+c.overlap).toFixed(2)}</span></td><td>v${esc(c.parser_version)}</td><td>${c.bad && c.bad.length ? esc(c.bad.join(", ")) : `<span class="si-mut">none</span>`}</td></tr>`).join("")}</tbody></table></div>` : `<p class="si-empty">No checks yet.</p>`}</section>`;
    p.innerHTML = h;
  }

  function jobHTML(j) {
    const status = j.status === "ok" ? `<span class="si-ok">accepted</span>` : j.status === "running" ? `<span class="si-mut">running</span>` : `<span class="si-bad">${esc(j.status || "failed")}</span>`;
    const atts = j.attempts || [];
    let h = `<article class="si-job"><header><b>Job ${esc(String(j.id).replace(/^run:.*:/, "#"))}</b> · ${esc(j.reason === "repair" ? "repair" : "new parser")} · ${status}${j.version ? ` · made v${esc(j.version)}` : ""}</header>
      <dl class="si-kv"><div><dt>Provider</dt><dd>${esc(j.provider || "–")}</dd></div><div><dt>Model</dt><dd>${esc(j.model === "coding-agent" ? "a coding agent" : /fake-writer/.test(j.model || "") ? "test writer (title only)" : j.model || "–")}</dd></div>
        <div><dt>Samples</dt><dd>${fmt(j.n_samples)}</dd></div><div><dt>Time</dt><dd>${j.secs != null ? ms(j.secs * 1000) : "–"}</dd></div>
        <div><dt>Cost</dt><dd>${money(j.cost_usd, j.metered)}</dd></div><div><dt>Agreement</dt><dd>${pct(j.agreement, 1)}</dd></div><div><dt>Coverage</dt><dd>${pct(j.coverage, 1)}</dd></div>
        ${j.error ? `<div class="wide"><dt>Why not accepted</dt><dd class="si-bad">${esc(j.error)}</dd></div>` : ""}</dl>`;
    if (atts.length) h += `<div class="si-tablewrap"><table class="si-table"><caption class="si-cap">Attempts</caption><thead><tr><th scope="col" class="n">#</th><th scope="col" class="n">Agreement</th><th scope="col" class="n">Coverage</th><th scope="col" class="n">Checked on</th><th scope="col">Result</th><th scope="col" class="n">Cost</th></tr></thead><tbody>${atts.map((a) => `<tr><td class="n">${esc(a.attempt)}</td><td class="n">${pct(a.agreement, 1)}</td><td class="n">${pct(a.coverage, 1)}</td><td class="n">${a.n != null ? fmt(a.n) + " pages" : "–"}</td><td>${a.accepted ? `<span class="si-ok">accepted</span>` : a.accepted === false ? `<span class="si-bad">not accepted</span>${a.why && a.why.length ? ": " + esc(a.why.join("; ")) : ""}` : "–"}</td><td class="n">${money(a.cost_usd, j.metered)}</td></tr>`).join("")}</tbody></table></div>`;
    // checks: per field
    const ck = j.checks || {};
    const req = ck.required || {};
    if (Object.keys(req).length || ck.agreement != null) {
      h += `<h4 class="si-h4">Sample checks</h4><p class="si-note">${ck.n != null ? `Checked on ${fmt(ck.n)} sample pages` : "Checks"}${ck.agreement != null ? `: agreement ${pct(ck.agreement, 1)} of ${fmt(ck.judged)} values` : ""}${ck.conflicts != null ? `, ${fmt(ck.conflicts)} source conflicts` : ""}.</p>
        <div class="si-tablewrap"><table class="si-table"><thead><tr><th scope="col">Field</th><th scope="col" class="n">Filled / pages that show it</th><th scope="col">Laya on the samples</th></tr></thead><tbody>${Object.entries(req).map(([f, ab]) => { const lv = (ck.laya_live || {})[f]; return `<tr><th scope="row">${esc(f)}</th><td class="n"><span class="${ab[0] === ab[1] ? "si-ok" : "si-bad"}">${esc(ab[0])}/${esc(ab[1])}</span></td><td>${lv ? esc(lv[0] + "/" + lv[1]) + " agree" : "–"}</td></tr>`; }).join("")}
          ${Object.entries(ck.laya_live || {}).filter(([f]) => !(f in req)).map(([f, lv]) => `<tr><th scope="row">${esc(f)}</th><td class="n"><span class="si-mut">optional</span></td><td>${esc(lv[0] + "/" + lv[1])} agree</td></tr>`).join("")}</tbody></table></div>
        ${(ck.laya_unreliable || []).length ? `<p class="si-note">Laya was unreliable here on ${esc(ck.laya_unreliable.join(", "))}: the checks leave those to the page data and the screenshots.</p>` : ""}`;
    }
    (j.check_results || []).filter((c) => c.check && c.check !== "samples").forEach((c) => { h += `<p class="si-note">${esc(c.check)} check: ${c.ok === true ? "passed" : c.ok === false ? "failed" : "run"}${c.n != null ? ` on ${fmt(c.n)}` : ""}.</p>`; });
    // screenshot check
    const vis = j.visual || {}, pages = vis.pages || [], sum = vis.summary || (ck.visual || null);
    if (pages.length || (vis.verdicts || []).length) {
      const slo = S.site && S.site.summary && S.site.summary.left_out;
      h += `<h4 class="si-h4">The screenshot check</h4><p class="si-note">The writer looked at screenshots of the sample pages with each field's element outlined${sum ? `: ${fmt(sum.ok)} of ${fmt(sum.judged)} values confirmed${sum.wrong ? `, ${fmt(sum.wrong)} wrong` : ""}${sum.not_shown ? `, ${fmt(sum.not_shown)} not visible` : ""}` : ""}.${slo && slo.shots ? ` ${fmt(slo.shots)} of this site's screenshots are not shown (personal data); the verdicts are as the writer gave them.` : ""}</p>`;
      h += `<div class="si-thumbs">${pages.map((pg) => { const u = (pg.outlined || [])[0] || (pg.plain || [])[0]; return u ? shotBtn(u, `Page ${pg.letter || ""}${(pg.outlined || [])[0] ? ", fields outlined" : ""} · ${path(pg.url)}`) : `<div class="si-thumb none"><span>Page ${esc(pg.letter || "")}: no screenshot kept</span></div>`; }).join("")}</div>`;
      const verd = vis.verdicts && vis.verdicts.length ? vis.verdicts : ((atts[atts.length - 1] || {}).verdicts || []);
      if (verd.length) {
        const letters = [...new Set(verd.map((v) => v.page))], fields = [...new Set(verd.map((v) => v.field))];
        h += `<div class="si-tablewrap"><table class="si-table si-verdicts"><caption class="si-cap">Verdict per page and field: ✓ confirmed · ✗ wrong · – missing · ? not visible (hover for the values)</caption><thead><tr><th scope="col">Field</th>${letters.map((l) => `<th scope="col" class="c">${esc(l)}</th>`).join("")}</tr></thead><tbody>${fields.map((f) => `<tr><th scope="row">${esc(f)}</th>${letters.map((l) => { const x = verd.find((v) => v.field === f && v.page === l); if (!x) return "<td></td>"; const [g, cls, what] = VERDICT[x.verdict] || ["", "", x.verdict]; const tip = `${what}: ${JSON.stringify(x.value)}${x.shown_value ? " · shown: " + x.shown_value : ""}${x.note ? " · " + x.note : ""}`; return `<td class="c si-${cls}" title="${esc(tip)}"><span aria-label="${esc(what)}">${g}</span></td>`; }).join("")}</tr>`).join("")}</tbody></table></div>`;
      }
    }
    const notes = atts.map((a) => a.notes).filter(Boolean);
    if (notes.length) h += `<details class="si-more"><summary>The writer's notes</summary>${notes.map((n, i) => `<p class="si-quote"><b>Attempt ${i + 1}:</b> ${esc(n)}</p>`).join("")}</details>`;
    const be = j.backend;
    if (be && (be.platform || be.note)) h += `<p class="si-note">Backend: ${esc(be.platform || "–")}${be.note ? " · " + esc(be.note) : ""}</p>`;
    return h + `</article>`;
  }

  /* ---------------- screenshots ---------------- */
  function shotBtn(u, cap, i) {
    return `<button type="button" class="si-thumb" data-si-shot="${esc(u)}" data-si-cap="${esc(cap)}" aria-label="Open screenshot: ${esc(cap)}"><img src="${esc(u)}" alt="" loading="lazy" decoding="async"><span>${esc(cap)}</span></button>`;
  }
  function renderShots() {
    const p = root.querySelector("#si-panel"), d = S.shots || { shots: [] };
    const lo0 = S.site && S.site.summary && S.site.summary.left_out;
    if (!d.shots.length) { p.innerHTML = `<p class="si-empty">${esc(d.note || "No screenshots of this site.")}</p>${lo0 && lo0.shots ? `<p class="si-leftout">${fmt(lo0.shots)} screenshot${lo0.shots === 1 ? "" : "s"} not shown (personal data).</p>` : ""}`; return; }
    const by = {};
    d.shots.forEach((s) => { const k = (s.page_url || "") + "|" + (s.letter || ""); (by[k] = by[k] || { url: s.page_url, letter: s.letter, items: [] }).items.push(s); });
    const lo = S.site && S.site.summary && S.site.summary.left_out;
    p.innerHTML = `<p class="si-note">${fmt(d.shots.length)} screenshots of ${fmt(Object.keys(by).length)} pages: plain, and with the parser's elements outlined.</p>${lo && lo.shots ? `<p class="si-leftout">${fmt(lo.shots)} screenshot${lo.shots === 1 ? "" : "s"} not shown (personal data).</p>` : ""}` +
      Object.values(by).map((g) => `<section class="si-sec"><h3 class="si-h4">Page ${esc(g.letter || "")} <span class="si-mut">${esc(short(path(g.url), 90))}</span></h3>
        <div class="si-thumbs">${g.items.map((s) => shotBtn(s.url, `Page ${g.letter || ""} · ${s.kind === "outlined" ? "fields outlined" : "plain"}${s.tile > 1 ? " · part " + s.tile : ""}`)).join("")}</div></section>`).join("");
  }

  /* ---------------- lightbox ---------------- */
  function openLightbox(btn) {
    const lb = root.querySelector("#si-lightbox");
    S.box = { list: [...root.querySelectorAll("[data-si-shot]")], btn };
    S.box.i = Math.max(0, S.box.list.indexOf(btn));
    lb.hidden = false;
    paintLightbox();
    root.querySelector("#si-lb-close").focus();
  }
  function paintLightbox() {
    const b = S.box.list[S.box.i]; if (!b) return;
    root.querySelector("#si-lb-img").src = b.dataset.siShot;
    root.querySelector("#si-lb-img").alt = b.dataset.siCap || "Screenshot";
    root.querySelector("#si-lb-cap").textContent = `${b.dataset.siCap || ""} (${S.box.i + 1} of ${S.box.list.length})`;
    root.querySelector("#si-lb-prev").disabled = S.box.i === 0;
    root.querySelector("#si-lb-next").disabled = S.box.i >= S.box.list.length - 1;
  }
  function stepLightbox(dir) { if (!S.box) return; S.box.i = Math.max(0, Math.min(S.box.list.length - 1, S.box.i + dir)); paintLightbox(); }
  function closeLightbox(silent) {
    const lb = root && root.querySelector("#si-lightbox"); if (!lb || lb.hidden) return;
    lb.hidden = true;
    const b = S.box && S.box.list[S.box.i];
    S.box = null;
    if (!silent && b && document.contains(b)) b.focus();
  }

  /* ---------------- events inside ---------------- */
  function onClick(e) {
    const t = e.target;
    if (t.closest("[data-si-close]")) { close(); return; }
    if (t.closest("#si-all") || t.closest("[data-si-index]")) { openIndex(); return; }
    const sr = t.closest("[data-si-host]"); if (sr) { open(sr.dataset.siHost, { source: sr.dataset.siSource }); return; }
    const sw = t.closest("[data-si-src]"); if (sw) { open(S.host, { source: sw.dataset.siSrc }); return; }
    const tab = t.closest("[data-si-tab]"); if (tab) { setTab(tab.dataset.siTab); return; }
    const rb = t.closest("[data-si-route]"); if (rb) { S.route = rb.dataset.siRoute; S.reqs = null; loadTab(); return; }
    const back = t.closest("[data-si-back]"); if (back) { const rid = S.rid; S.rid = null; root.querySelector("#si-split").classList.remove("has-detail"); root.querySelectorAll("#si-reqbody tr.sel").forEach((x) => x.classList.remove("sel")); const b = root.querySelector(`.si-rowbtn[data-si-rid="${CSS.escape(String(rid))}"]`); if (b) b.focus(); root.querySelector("#si-detail").innerHTML = `<p class="si-empty">Pick a request to see the response it got, Laya and the parser field by field, the router's decision and the page.</p>`; return; }
    const go = t.closest("[data-si-goreq]"); if (go) { S.rowNo = null; S.tab = "requests"; S.key = ""; S.route = ""; S.reqs = null; S.rid = String(go.dataset.siGoreq); root.querySelectorAll(".si-tab").forEach((b) => { const on = b.dataset.siTab === "requests"; b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; }); loadTab(); return; }
    const shot = t.closest("[data-si-shot]"); if (shot) { openLightbox(shot); return; }
    const row = t.closest("tr[data-si-rid]"); if (row) { S.rowNo = +row.dataset.siNo || null; showRequest(row.dataset.siRid); }
  }
  function onChange(e) {
    if (e.target.id === "si-keysel") { S.key = e.target.value; S.reqs = null; loadTab(); }
    else if (e.target.id === "si-buildkey") { S.buildKey = e.target.value; S.diff = 0; renderBuild(); root.querySelector("#si-buildkey")?.focus(); }
    else if (e.target.id === "si-diffsel") { S.diff = +e.target.value; renderBuild(); root.querySelector("#si-diffsel")?.focus(); }
  }
  function focusables(scope) {
    return [...scope.querySelectorAll('a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary, [tabindex]:not([tabindex="-1"])')]
      .filter((x) => !x.closest("[hidden]") && x.offsetParent !== null);
  }
  function onKey(e) {
    const lb = root.querySelector("#si-lightbox");
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); if (!lb.hidden) closeLightbox(); else close(); return; }
    if (!lb.hidden && (e.key === "ArrowLeft" || e.key === "ArrowRight")) { e.preventDefault(); stepLightbox(e.key === "ArrowLeft" ? -1 : 1); return; }
    if (e.key === "Tab") {
      const scope = lb.hidden ? dlg : lb, f = focusables(scope);
      if (!f.length) { e.preventDefault(); return; }
      const i = f.indexOf(document.activeElement);
      if (e.shiftKey && (i <= 0)) { e.preventDefault(); f[f.length - 1].focus(); }
      else if (!e.shiftKey && (i === f.length - 1 || i === -1)) { e.preventDefault(); f[0].focus(); }
      return;
    }
    const tab = e.target.closest && e.target.closest("[role=tab]");
    if (tab && (e.key === "ArrowRight" || e.key === "ArrowLeft" || e.key === "Home" || e.key === "End")) {
      e.preventDefault();
      const ids = TABS.map((x) => x[0]); let i = ids.indexOf(tab.dataset.siTab);
      i = e.key === "Home" ? 0 : e.key === "End" ? ids.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + ids.length) % ids.length;
      setTab(ids[i], true);
    }
  }
  // focus never leaves the open dialog (a click on the page behind lands on the scrim)
  document.addEventListener("focusin", (e) => {
    if (!S.open || !root || root.contains(e.target)) return;
    const lb = root.querySelector("#si-lightbox");
    (lb.hidden ? (root.querySelector(".si-x") || dlg) : root.querySelector("#si-lb-close")).focus();
  });

  /* ---------------- opening from the page ---------------- */
  const targets = [];
  function hostFromText(txt) {
    const raw = String(txt || "").split(" · ")[0].replace(/[……]+$/, "").trim().toLowerCase();
    if (!raw) return null;
    const S2 = window.PG && window.PG.S;
    if (S2 && S2.sites) {
      const hosts = Object.values(S2.sites).map((s) => s.host).filter(Boolean);
      const exact = hosts.find((h) => h.toLowerCase() === raw);
      if (exact) return exact;
      const pre = hosts.find((h) => h.toLowerCase().startsWith(raw));
      if (pre) return pre;
    }
    return /\./.test(raw) ? raw : null;
  }
  function hostOf(el) {
    if (el.dataset.site) return el.dataset.site;
    for (const t of targets) if (el.matches(t.sel)) { try { return t.host(el); } catch (_) { return null; } }
    return null;
  }
  function successor(info) {
    const scope = (info.box && document.getElementById(info.box)) || document;
    return [...scope.querySelectorAll("[data-si-target], [data-site]")].find((x) => x.getAttribute("aria-label") === info.label) || null;
  }
  function decorate() {
    decorateAll();
    const rf = S.refocus;
    if (rf && !S.open) {
      if (Date.now() > rf.until) S.refocus = null;
      else if (!document.activeElement || document.activeElement === document.body) { const x = successor(rf); if (x) x.focus(); }
    }
  }
  function decorateAll() {
    targets.forEach((t) => document.querySelectorAll(t.sel).forEach((el) => {
      if (el.dataset.siDone === "1" || (root && root.contains(el))) return;
      const h = hostOf(el); if (!h) return;
      el.dataset.siDone = "1"; el.dataset.siTarget = "1";
      el.classList.add("si-hook");
      if (!/^(BUTTON|A)$/.test(el.tagName)) { el.setAttribute("role", "button"); el.setAttribute("tabindex", "0"); }
      el.setAttribute("aria-label", `Open the site inspector: ${h}`);
      if (!el.getAttribute("title") || el.tagName.toLowerCase() === "g") el.setAttribute("title", `Open ${h} in the site inspector`);
    }));
    document.querySelectorAll("[data-site]:not([data-si-done])").forEach((el) => {
      el.dataset.siDone = "1"; el.classList.add("si-hook");
      if (!/^(BUTTON|A)$/.test(el.tagName) && !el.hasAttribute("tabindex")) { el.setAttribute("role", "button"); el.setAttribute("tabindex", "0"); }
      if (!el.getAttribute("aria-label")) el.setAttribute("aria-label", `Open the site inspector: ${el.dataset.site}`);
    });
  }
  function hit(e) {
    if (root && root.contains(e.target)) return null;
    if (!e.target.closest) return null;
    let el = e.target.closest("[data-site], [data-si-target]");
    if (!el) for (const t of targets) { el = e.target.closest(t.sel); if (el) break; }
    if (!el) return null;
    const h = hostOf(el);
    return h ? { el, h } : null;
  }
  document.addEventListener("click", (e) => {
    const x = hit(e); if (!x) return;
    if (e.target.closest("button, a, input, select, textarea") && e.target.closest("button, a, input, select, textarea") !== x.el && x.el.contains(e.target.closest("button, a, input, select, textarea"))) return; // a control inside the hook keeps its own job
    e.preventDefault(); e.stopPropagation();
    open(x.h, { key: x.el.dataset.siteKey || null, request: x.el.dataset.siteRequest || null });
  }, true);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const x = hit(e); if (!x || x.el !== e.target || /^(BUTTON|A)$/.test(x.el.tagName)) return;
    e.preventDefault(); e.stopPropagation();
    open(x.h, { key: x.el.dataset.siteKey || null, request: x.el.dataset.siteRequest || null });
  }, true);

  let mo = null;
  function mount(opts) {
    opts = opts || {};
    if (typeof opts.pageEvents === "function") pageSource = opts.pageEvents;
    if (opts.pageLabel != null) pageLabel = opts.pageLabel;  // a design's own recording names itself (design C)
    (opts.targets || []).forEach((t) => targets.push(t));
    if (opts.shared !== false) DEFAULT_TARGETS.forEach((t) => { if (!targets.some((x) => x.sel === t.sel)) targets.push(t); });
    if (opts.indexButton) {
      const at = document.querySelector(opts.indexButton.after);
      if (at && !document.querySelector(".si-indexbtn")) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "si-indexbtn " + (opts.indexButton.cls || "");
        b.textContent = opts.indexButton.label || "All sites";
        b.title = "Every site with its requests, parser builds and screenshots";
        b.addEventListener("click", () => openIndex());
        at.insertAdjacentElement(opts.indexButton.where || "afterend", b);
      }
    }
    decorate();
    if (!mo) {
      // synchronous (a microtask after each redraw, before paint): a redrawn site list is clickable at once
      mo = new MutationObserver((muts) => { if (root && muts.every((m) => root.contains(m.target))) return; decorate(); });
      mo.observe(document.body, { childList: true, subtree: true });
    }
  }
  // Elements the playground's shared core (ui/shared/core.js) renders in every Scrape.do design
  const DEFAULT_TARGETS = [
    { sel: "#sitecards .srow[data-key]", host: (el) => el.dataset.key.split("|")[0] },
    { sel: "#legend .site", host: (el) => { const m = el.querySelector(".sitemark[title]"); return m ? m.getAttribute("title") : hostFromText(el.querySelector(".h")?.textContent); } },
    { sel: "#sitelist .sgroup header .h", host: (el) => el.getAttribute("title") || hostFromText(el.textContent) }
  ];

  window.SiteInspector = { open, close, openIndex, mount, version: "1.1", features: ["pageEvents", "pageLabel"], _state: S };
})();

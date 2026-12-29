"use strict";
// Autoparser UI: polls /v1/state for numbers and cards, listens to /v1/events (SSE) for animations and the feed.

const $ = (id) => document.getElementById(id);
const STATE_LABEL = { LEARNING: "Learning", BUILDING: "Building", ACTIVE: "Active", DEGRADED: "Degraded", REPAIRING: "Repairing", LAYA_ONLY: "Laya only" };
const TYPE_LABEL = { ecommerce_product: "Product", real_estate_listing: "Real estate" };
let last = null;
let settingsLoaded = false;

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function fmt(n) { return (n ?? 0).toLocaleString("en-US"); }
function hostOf(key) { return key.split("|")[0]; }
function patternOf(key) { return key.split("|").slice(2).join("|"); }

async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  if (!r.ok) throw new Error((await r.text()).slice(0, 200));
  return r.json();
}

// ------------------------------------------------------------------ state polling
async function poll() {
  try {
    const st = await api("/v1/state");
    last = st;
    render(st);
  } catch (e) {
    $("laya-pill").textContent = "server offline";
    $("laya-pill").className = "pill err";
  } finally {
    setTimeout(poll, 1000);
  }
}

function render(st) {
  const t = st.totals;
  $("s-req").textContent = fmt(t.requests);
  $("s-laya").textContent = fmt(t.laya_calls);
  $("s-parser").textContent = fmt(t.parser_calls);
  $("s-saved").textContent = `${Math.round(t.laya_saved_pct)}%`;
  $("s-writer").textContent = `${fmt(t.writer_jobs)}`;
  $("s-writer-l").textContent = `Writer jobs · $${(t.writer_cost_usd || 0).toFixed(2)}`;
  const m = t.median_ms || {};
  $("s-lat").textContent = `${m.laya ?? "–"} / ${m.parser ?? "–"} / ${m.both ?? "–"}`;

  const lp = $("laya-pill");
  lp.textContent = st.laya.state === "ready" ? "Laya ready" : st.laya.state === "error" ? "Laya error" : "Laya loading…";
  lp.className = "pill " + (st.laya.state === "ready" ? "ready" : st.laya.state === "error" ? "err" : "");
  if (document.activeElement !== $("mode")) $("mode").value = st.mode;
  $("store-html").checked = !!st.store_html;
  $("n-sdo-sub").textContent = st.mode === "replay" ? "replay cache" : st.mode === "record" ? "live + record" : "live";

  const running = st.demo && st.demo.running;
  const b = $("demo-btn");
  b.textContent = running ? `Stop demo run (${fmt(st.demo.sent)}/${fmt(st.demo.total)})` : "Start demo run";
  b.classList.toggle("stop", !!running);
  const pb = $("pause-btn");
  pb.hidden = !running;
  pb.textContent = st.demo && st.demo.paused ? "Resume" : "Pause";

  $("n-laya-sub").textContent = `${fmt(t.laya_calls)} calls`;
  $("n-parser-sub").textContent = `${fmt(t.parser_calls)} calls`;
  const samples = st.keys.reduce((a, k) => a + k.stack, 0);
  $("n-stack-sub").textContent = `${st.keys.length} keys · ${fmt(samples)} samples`;
  const writerNode = $("n-writer");
  writerNode.classList.toggle("active", t.writer_running > 0);
  $("n-writer-sub").textContent = t.writer_running > 0 ? `writing ${t.writer_running} parser${t.writer_running > 1 ? "s" : ""}` : `idle · $${(t.writer_cost_usd || 0).toFixed(2)}`;

  renderCards(st);
  if (!settingsLoaded) renderSettings(st.settings, st.descriptions);
}

function sparkline(vals, s) {
  const w = 160, h = 34, n = vals.length;
  if (!n) return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"></svg>`;
  const y = (v) => (h - 3) - Math.max(0, Math.min(1, v)) * (h - 6);
  const x = (i) => (n === 1 ? w / 2 : 3 + (i * (w - 6)) / (n - 1));
  const pts = vals.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const dots = vals.map((v, i) => `<circle class="dot ${v < s.OVERLAP_LOW ? "bad" : ""}" cx="${x(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="2.4"/>`).join("");
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <line class="th" x1="0" x2="${w}" y1="${y(s.OVERLAP_HIGH)}" y2="${y(s.OVERLAP_HIGH)}"/>
    <line class="th" x1="0" x2="${w}" y1="${y(s.OVERLAP_LOW)}" y2="${y(s.OVERLAP_LOW)}"/>
    <polyline class="ln" points="${pts}"/>${dots}</svg>`;
}

function noteFor(k, nl) {
  if (k.job) return `The writer is ${k.job.reason === "repair" ? "repairing the parser" : "writing a parser"} · ${Math.round(Date.now() / 1000 - k.job.started)} s · Laya serves meanwhile`;
  if (k.note) return k.note;
  if (k.state === "LEARNING") return `Laya serves and learns: ${Math.max(0, nl - k.stack)} more samples to a parser`;
  return "";
}

function cardHtml(k, s) {
  const nl = k.n_learn || s.N_LEARN;
  const filled = Math.min(k.stack, nl);
  const parserState = k.state === "ACTIVE" || k.state === "DEGRADED";
  const segs = Array.from({ length: 10 }, (_, i) => `<i class="${i < Math.round((filled / nl) * 10) ? "on" : ""}"></i>`).join("");
  const ladder = s.K_LADDER.map((r) => `<span class="${r === k.k ? "on" : ""}">${r}</span>`).join("");
  const toCheck = parserState ? Math.max(0, k.k - k.n_since_check) : null;
  const ov = k.last_overlap == null ? "–" : k.last_overlap.toFixed(2);
  const ver = k.parser_version ? `v${k.parser_version}` : "no parser";
  return `
    <div class="k-top">
      <div><div class="k-host">${esc(k.host)}</div><div class="k-type">${esc(TYPE_LABEL[k.page_type] || k.page_type)}</div></div>
      <span><button class="star-btn ${k.starred ? "on" : ""}" data-star="${esc(k.host)}" data-on="${k.starred ? 1 : 0}" title="${k.starred ? "Unstar" : "Star to follow it: pinned first"}">${k.starred ? "★" : "☆"}</button><span class="badge ${k.state}">${STATE_LABEL[k.state] || k.state}</span></span>
    </div>
    <div class="k-pattern">${esc(k.pattern)}</div>
    <div class="row"><span class="lbl">Stack</span><div class="stack ${parserState ? "done" : ""}">${segs}</div><span class="stack-n" title="${k.stack} samples held">${filled}/${nl}${k.parser_version ? " ✓" : ""}</span></div>
    <div class="row"><span class="lbl">K</span><div class="ladder ${parserState ? "" : "off"}">${ladder}</div></div>
    <div class="row"><span class="lbl">Overlap</span>${sparkline(k.overlaps || [], s)}<span class="ov">${ov}</span></div>
    <div class="counts">
      <span>Laya <b>${fmt(k.n_laya)}</b></span><span>Parser <b>${fmt(k.n_parser)}</b></span>
      <span>${ver}${k.agreement != null ? ` · <b>${Math.round(k.agreement * 100)}%</b>` : ""}</span>
      ${k.validated_on ? `<span title="Every request the site sent before the parser went live was checked">validated on <b>${k.validated_on}</b></span>` : ""}
      ${k.visual && k.visual.judged ? `<span class="${k.visual.ok === k.visual.judged ? "vis-ok" : "vis-bad"}" title="Fields confirmed by the writer on screenshots">seen <b>${k.visual.ok}/${k.visual.judged}</b></span>` : ""}
      ${k.laya_failure ? `<span class="fail-chip" title="The verified parser showed Laya wrong on this site: its pages are kept as training data">Laya <b>${k.laya_failure.acc != null ? Math.round(k.laya_failure.acc * 100) + "%" : "?"}</b> here · <b>${k.laya_failure.pages}</b> pages kept</span>`
        : (k.laya_grade && k.laya_grade.acc != null ? `<span title="Laya against the verified parser on this site">Laya <b>${Math.round(k.laya_grade.acc * 100)}%</b> here</span>` : "")}
      ${toCheck != null ? `<span>check in <b>${toCheck}</b></span>` : ""}
      ${parserState ? `<button class="brk" data-key="${esc(k.key)}" title="Corrupt this parser to show a repair">Break</button>` : ""}
    </div>
    <div class="note">${esc(noteFor(k, nl))}</div>`;
}

// ------------------------------------------------------------------ card filters (chips combine with AND; type chips are either/or)
const FILTERS = {
  visual: (k) => !!(k.visual && k.visual.judged),
  visual_bad: (k) => !!(k.visual && k.visual.judged && k.visual.ok < k.visual.judged),
  backend: (k) => !!(k.endpoint && k.endpoint.validated),
  newb: (k) => k.validated_on != null,
  oldb: (k) => !!k.parser_version && k.validated_on == null,
  noparser: (k) => !k.parser_version,
  attention: (k) => ["DEGRADED", "REPAIRING", "LAYA_ONLY"].includes(k.state),
  failure: (k) => !!k.laya_failure,
  starred: (k) => !!k.starred,
  product: (k) => k.page_type === "ecommerce_product",
  realestate: (k) => k.page_type === "real_estate_listing",
};
const fstate = { on: new Set(), q: "" };
try { const saved = JSON.parse(localStorage.getItem("ap-filters") || "{}"); fstate.on = new Set((saved.on || []).filter((f) => FILTERS[f])); fstate.q = saved.q || ""; } catch (e) { /* private window */ }
function saveFilters() { try { localStorage.setItem("ap-filters", JSON.stringify({ on: [...fstate.on], q: fstate.q })); } catch (e) { /* ignore */ } }
function matches(k) {
  if (fstate.q && !k.host.toLowerCase().includes(fstate.q.toLowerCase())) return false;
  for (const f of fstate.on) if (!FILTERS[f](k)) return false;
  return true;
}
function renderFilters(keys) {
  for (const b of document.querySelectorAll("#filters .chip[data-f]")) {
    const n = keys.filter(FILTERS[b.dataset.f]).length;
    b.querySelector("b").textContent = n;
    b.classList.toggle("zero", n === 0);
    b.setAttribute("aria-pressed", fstate.on.has(b.dataset.f) ? "true" : "false");
  }
  $("f-clear").hidden = !fstate.on.size && !fstate.q;
}
$("f-search").value = fstate.q;
$("f-search").addEventListener("input", (e) => { fstate.q = e.target.value.trim(); saveFilters(); if (last) renderCards(last); });
$("filters").addEventListener("click", (e) => {
  const b = e.target.closest(".chip");
  if (!b) return;
  if (b.id === "f-clear") { fstate.on.clear(); fstate.q = ""; $("f-search").value = ""; }
  else {
    const f = b.dataset.f;
    if (fstate.on.has(f)) fstate.on.delete(f);
    else {
      if (b.dataset.group) for (const o of document.querySelectorAll(`#filters .chip[data-group="${b.dataset.group}"]`)) fstate.on.delete(o.dataset.f);
      fstate.on.add(f);
    }
  }
  saveFilters();
  if (last) renderCards(last);
});

function renderCards(st) {
  const box = $("cards");
  const shown = st.keys.filter(matches).length;
  renderFilters(st.keys);
  $("keys-count").textContent = st.keys.length ? (shown === st.keys.length ? `(${st.keys.length})` : `(${shown} of ${st.keys.length})`) : "";
  box.classList.toggle("many", st.keys.length > 12);
  if (!st.keys.length) {
    if (!box.querySelector(".empty")) box.innerHTML = `<p class="empty">No traffic yet. Press <b>Start demo run</b>.</p>`;
    return;
  }
  const empty = box.querySelector(".empty");
  if (empty) empty.remove();
  const seen = new Set();
  for (const k of st.keys) {
    const id = "k-" + btoa(unescape(encodeURIComponent(k.key))).replace(/[^a-zA-Z0-9]/g, "");
    seen.add(id);
    let el = document.getElementById(id);
    if (!el) {
      el = document.createElement("article");
      el.id = id;
      box.appendChild(el);
    }
    const html = cardHtml(k, st.settings);
    if (el._html !== html) { el.innerHTML = html; el._html = html; }
    el.className = `kcard ${k.state}${k.starred ? " starred" : ""}`;
    el.style.order = k.starred ? -1 : 0;  // starred sites first
    el.hidden = !matches(k);
    el.dataset.key = k.key;
    el.title = "Click to see every request of this site";
  }
  for (const el of [...box.children]) if (el.id && !seen.has(el.id)) el.remove();
  let none = box.querySelector(".nomatch");
  if (!shown && !none) { none = document.createElement("p"); none.className = "empty nomatch"; none.textContent = "No site matches these filters."; box.prepend(none); }
  if (shown && none) none.remove();
}

// ------------------------------------------------------------------ settings
function renderSettings(s, d) {
  const form = $("settings-form");
  const rows = [];
  for (const [name, v] of Object.entries(s)) {
    const val = typeof v === "object" ? JSON.stringify(v) : String(v);
    let input;
    if (typeof v === "boolean") input = `<select name="${name}"><option ${v ? "selected" : ""}>true</option><option ${!v ? "selected" : ""}>false</option></select>`;
    else if (name === "MODE") input = `<select name="${name}">${["replay", "live", "record"].map((m) => `<option ${m === v ? "selected" : ""}>${m}</option>`).join("")}</select>`;
    else input = `<input name="${name}" value="${esc(val)}">`;
    rows.push(`<label>${esc(d[name] || name)}<small>${name}</small></label>${input}`);
  }
  form.innerHTML = rows.join("");
  settingsLoaded = true;
}

async function saveSettings() {
  const out = {};
  const cur = last ? last.settings : {};
  for (const el of $("settings-form").elements) {
    const name = el.name; if (!name) continue;
    const before = typeof cur[name] === "object" ? JSON.stringify(cur[name]) : String(cur[name]);
    if (el.value !== before) out[name] = el.value;
  }
  if (!Object.keys(out).length) { $("settings-msg").textContent = "nothing changed"; return; }
  try {
    await api("/v1/settings", out);
    $("settings-msg").textContent = `saved: ${Object.keys(out).join(", ")}`;
    settingsLoaded = false;
  } catch (e) { $("settings-msg").textContent = "error: " + e.message; }
}

// ------------------------------------------------------------------ tokens (animation)
const svgNS = "http://www.w3.org/2000/svg";
let live = 0;
function token(pathId, cls, ms = 900, delay = 0) {
  if (live > 60 || document.hidden) return;
  const path = $(pathId);
  if (!path) return;
  const len = path.getTotalLength();
  const c = document.createElementNS(svgNS, "circle");
  c.setAttribute("r", cls === "write" ? 9 : 7);
  c.setAttribute("class", "token " + cls);
  live++;
  setTimeout(() => {
    $("tokens").appendChild(c);
    const t0 = performance.now();
    const step = (now) => {
      const p = Math.min(1, (now - t0) / ms);
      const e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
      const pt = path.getPointAtLength(e * len);
      c.setAttribute("cx", pt.x); c.setAttribute("cy", pt.y);
      if (p < 1) requestAnimationFrame(step); else { c.remove(); live--; }
    };
    requestAnimationFrame(step);
  }, delay);
}
function flash(id) {
  const n = $(id); if (!n) return;
  n.classList.remove("flash"); void n.getBBox(); n.classList.add("flash");
}

// ------------------------------------------------------------------ feed
function feed(text, cls = "", ts) {
  const li = document.createElement("li");
  li.className = cls;
  const d = new Date((ts || Date.now() / 1000) * 1000);
  li.innerHTML = `<span class="t">${d.toLocaleTimeString("en-GB")}</span>${text}`;
  const f = $("feed");
  f.prepend(li);
  while (f.children.length > 80) f.lastChild.remove();
}
function who(ev) {
  if (!ev.key) return "";
  const h = hostOf(ev.key);
  const star = last && last.keys && last.keys.some((k) => k.host === h && k.starred) ? "★ " : "";
  return `${star}<b>${esc(h)}</b> <span class="muted">${esc(patternOf(ev.key))}</span>`;
}
const pct = (x) => `${Math.round((x || 0) * 100)}%`;

// ------------------------------------------------------------------ try any site (core/custom.py)
const CUSTOM_STATUS = { collecting: "finding pages", needs_agent: "waiting for the agent", agent_working: "agent finding pages",
                        testing: "in the demo", failed: "failed" };
function renderCustom(sites) {
  const items = sites.filter((r) => r.page_type).map((r) => `<li>
      <span class="star-btn on" aria-hidden="true">★</span><b class="h">${esc(r.host)}</b>
      <span class="muted">${esc(TYPE_LABEL[r.page_type] || r.page_type)}</span>
      <span class="st ${esc(r.status)}">${esc(CUSTOM_STATUS[r.status] || r.status)}</span>
      ${r.n_urls ? `<span>${r.n_urls} pages${r.by ? ` · by the ${esc(r.by)}` : ""}</span>` : ""}
      <span class="nt">${esc(r.note || "")}</span></li>`);
  $("custom-list").innerHTML = items.join("");
}
async function loadCustom() {
  try { renderCustom((await api("/v1/custom")).sites || []); } catch (e) { /* the server may be restarting */ }
}
setInterval(loadCustom, 2500);
loadCustom();
$("add-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = $("add-input").value.trim();
  if (!input) return;
  $("add-btn").disabled = true;
  $("add-msg").className = "muted add-msg";
  $("add-msg").textContent = "adding…";
  try {
    const r = await api("/v1/custom", { input, page_type: $("add-type").value });
    $("add-msg").textContent = `${r.host}: ${CUSTOM_STATUS[r.status] || r.status}`;
    $("add-input").value = "";
    loadCustom();
  } catch (err) {
    $("add-msg").className = "add-msg err";
    $("add-msg").textContent = err.message.replace(/^\{"detail":"|"\}$/g, "");
  } finally {
    $("add-btn").disabled = false;
  }
});

// ------------------------------------------------------------------ last response to the client (the demo is the client)
const resp = { rid: null, shown: null, key: null };
function tierOf(c) { return c == null ? "unsure" : c >= 0.95 ? "sure" : c >= 0.5 ? "check" : "unsure"; }
function srcLabel(s) {
  if (!s) return "";
  const t = String(s).split(":")[0];
  return { agree: "Laya + page data agree", structured: "page data", "brand-line": "brand line on the page", laya: "Laya",
           "laya-fill": "Laya (unsure fill)", price: "from the price", "price+tld": "price + country domain", jsonld: "JSON-LD",
           meta: "meta tag", itemprop: "microdata", dom: "page element", endpoint: "backend API" }[t] || t;
}
function renderResp(d) {
  const r = d.request, o = d.outputs || {};
  const served = o.parser || o.laya || {};
  const body = o.response ? { data: o.response.data, metadata: o.response.meta }
    : { data: served.data, metadata: { note: "rebuilt from the stored outputs (served before responses were stored)", route: r.route } };
  const m = body.metadata || {}, conf = m.fieldConfidence || served.confidence || {};
  const src = m.sources || (o.parser && o.parser.meta && o.parser.meta.used) || {};
  const ORDER = ["title", "price", "original_price", "currency", "in_stock", "brand", "sku", "rating", "review_count",
                 "bedrooms", "bathrooms", "area", "address", "breadcrumbs", "image", "description"];
  const data = Object.fromEntries(Object.entries(body.data || {}).sort(([a], [b]) => (ORDER.indexOf(a) + 1 || 99) - (ORDER.indexOf(b) + 1 || 99)));
  const short = (v) => { const s = typeof v === "object" ? JSON.stringify(v) : String(v); return s.length > 120 ? s.slice(0, 117) + "…" : s; };
  $("resp-sub").innerHTML = `<b>${esc(hostOf(r.key))}</b> · ${esc(ROUTE_LABEL[r.route] || r.route || "")} · ${r.total_ms ?? "–"} ms · request #${r.id}`
    + (m.missing && m.missing.length ? ` · <span class="ok-n">missing: ${esc(m.missing.join(", "))}</span>` : "");
  const rows = Object.entries(data).filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && !v.length)).map(([f, v]) => {
    const c = conf[f];
    return `<tr><td>${esc(f)}</td><td class="v" title="${esc(typeof v === "object" ? JSON.stringify(v) : String(v))}">${esc(short(v))}</td><td><span class="tier ${tierOf(c)}">${c == null ? "–" : Math.round(c * 100) + "%"}</span></td><td>${esc(srcLabel(src[f]))}</td></tr>`;
  }).join("");
  const empty = Object.entries(data).filter(([, v]) => v === null || v === "" || (Array.isArray(v) && !v.length)).map(([f]) => f);
  $("resp-body").innerHTML = `<div class="resp-grid">
      <div><table><thead><tr><th>Field</th><th>Value</th><th>Confidence</th><th>Source</th></tr></thead><tbody>${rows}</tbody></table>
        ${empty.length ? `<p class="muted" style="margin:6px 0 0;font-size:13px">Empty: ${esc(empty.join(", "))}</p>` : ""}</div>
      <div><pre>${esc(JSON.stringify(body, null, 2))}</pre></div></div>`;
  resp.key = r.key;
  $("resp-open").hidden = false;
}
setInterval(async () => {
  if (!resp.rid || resp.rid === resp.shown || document.hidden) return;
  const rid = resp.rid;
  resp.shown = rid;
  try { renderResp(await api(`/v1/requests/${rid}`)); } catch (e) { /* the next response will try again */ }
}, 1200);
$("resp-open").addEventListener("click", () => {
  if (!resp.key || !resp.shown) return;
  const rid = resp.shown;
  openInspector(resp.key);
  setTimeout(() => showRequest(rid), 250);
});

function onEvent(ev, replaying) {
  const anim = !replaying;
  switch (ev.type) {
    case "route":
      if (!anim) break;
      if (ev.route === "laya") token("p-laya", "laya");
      else if (ev.route === "parser") token("p-parser", "parser", 650);
      else { token("p-parser", "parser", 650); token("p-laya", "laya"); }
      break;
    case "sample": if (anim) token("p-sample", "sample", 600, 850); break;
    case "done":  // the response goes back to the client (us)
      if (anim) {
        token(ev.route === "laya" ? "p-resp-laya" : "p-resp-parser", "resp", 900);
        setTimeout(() => flash("n-client"), 900);
      }
      if (!replaying) resp.rid = ev.rid;
      break;
    case "check":
      if (anim) { token("p-check", "check", 700, 900); }
      if (ev.overlap < (last?.settings?.OVERLAP_LOW ?? 0.8)) feed(`${who(ev)}: check overlap <b>${ev.overlap.toFixed(2)}</b> (K ${ev.k})${ev.bad?.length ? ` · off: ${esc(ev.bad.join(", "))}` : ""}`, "bad", ev.ts);
      break;
    case "key.new": feed(`${who(ev)}: new key, Laya starts learning`, "", ev.ts); break;
    case "writer.started":
      if (anim) { token("p-writer", "writer", 1100); }
      feed(`${who(ev)}: the writer ${ev.reason === "repair" ? "repairs the parser" : "writes a parser"} from ${ev.samples} samples`, "writer", ev.ts);
      break;
    case "writer.validated": {
      const v = ev.visual || {};
      const seen = v.judged ? ` · screenshots ${v.ok}/${v.judged} ok` : "";
      feed(`${who(ev)}: attempt ${ev.attempt} checked on ${ev.n ?? "?"} requests: agreement <b>${pct(ev.agreement)}</b>${seen}${ev.ok ? " · <b>accepted</b>" : ""} ($${(ev.cost_usd || 0).toFixed(2)})`, "writer", ev.ts);
      break;
    }
    case "parser.activated":
      if (anim) { token("p-write", "write", 1100); setTimeout(() => flash("n-parser"), 1100); }
      feed(`${who(ev)}: parser <b>v${ev.version}</b> live · validated on ${ev.validated_on ?? "?"} requests · ${Math.round(ev.secs)} s · $${(ev.cost_usd || 0).toFixed(2)} · K ${ev.k}`, "good", ev.ts);
      break;
    case "writer.failed": feed(`${who(ev)}: writer ${ev.reason} not accepted: ${esc(ev.error || `agreement ${pct(ev.agreement)}`)}`, "bad", ev.ts); break;
    case "k.changed": feed(`${who(ev)}: K <b>${ev.frm} → ${ev.to}</b> (${esc(ev.why)})`, ev.to > ev.frm ? "k good" : "k bad", ev.ts); break;
    case "state.changed":
      if (["DEGRADED", "REPAIRING", "LAYA_ONLY"].includes(ev.to)) feed(`${who(ev)}: ${STATE_LABEL[ev.frm]} → <b>${STATE_LABEL[ev.to]}</b> (${esc(ev.why)})`, "bad", ev.ts);
      break;
    case "repair.triggered": feed(`${who(ev)}: overlap ${ev.overlap.toFixed(2)}: repair, Laya serves meanwhile`, "bad", ev.ts); break;
    case "parser.broken": feed(`${who(ev)}: parser v${ev.version} broken on purpose (demo)`, "bad", ev.ts); break;
    case "visual.rendered": if (ev.pages) feed(`${who(ev)}: the writer checks ${ev.pages} screenshot${ev.pages > 1 ? "s" : ""} of the parser (attempt ${ev.attempt})`, "writer", ev.ts); break;
    case "backend.checked": if (ev.recipe) feed(`${who(ev)}: ${esc(ev.platform)} backend endpoint found for ${ev.pages} page${ev.pages === 1 ? "" : "s"} (referee)`, "writer", ev.ts); break;
    case "parser.rolled_back": feed(`${who(ev)}: v${ev.frm} failed a check, rolled back to <b>v${ev.to}</b>`, "bad", ev.ts); break;
    case "parser.kept": feed(`${who(ev)}: repair not needed, v${ev.version} still passes on ${ev.n} requests`, "good", ev.ts); break;
    case "custom.added": feed(`★ <b>${esc(ev.host)}</b> added (${esc(TYPE_LABEL[ev.page_type] || "")}): finding its pages`, "", ev.ts); if (!replaying) loadCustom(); break;
    case "custom.needs_agent": feed(`★ <b>${esc(ev.host)}</b>: ${esc(ev.note)}`, "", ev.ts); if (!replaying) loadCustom(); break;
    case "custom.agent_working": feed(`★ <b>${esc(ev.host)}</b>: the agent is finding pages`, "", ev.ts); if (!replaying) loadCustom(); break;
    case "custom.testing": feed(`★ <b>${esc(ev.host)}</b>: ${esc(ev.note)}`, "good", ev.ts); if (!replaying) loadCustom(); break;
    case "custom.failed": feed(`★ <b>${esc(ev.host)}</b> failed: ${esc(ev.note)}`, "bad", ev.ts); if (!replaying) loadCustom(); break;
    case "agent.turn": feed(`${who(ev)}: a coding agent ${ev.phase === "write" ? "is writing the parser" : `is reviewing the screenshots (step ${ev.attempt})`}`, "", ev.ts); break;
    case "agent.answered": feed(`${who(ev)}: agent answered the ${esc(ev.phase)} step in ${Math.round(ev.secs)} s`, "", ev.ts); break;
    case "laya.failure": feed(`${who(ev)}: Laya only <b>${ev.acc != null ? Math.round(ev.acc * 100) + "%" : "?"}</b> right against the verified parser${(ev.proven_wrong || []).length ? ` (wrong on ${esc(ev.proven_wrong.join(", "))})` : ""} · failure site, <b>${ev.pages}</b> pages kept for training`, "bad", ev.ts); break;
    case "failure.harvested": feed(`${who(ev)}: kept <b>${ev.kept}</b> more pages for training (${ev.found} found in the sitemaps, ${ev.fetched} fetched)`, "", ev.ts); break;
    case "fetch.failed": feed(`${who(ev)}: fetch failed: ${esc(ev.error)}`, "bad", ev.ts); break;
    case "reset": feed("Reset: parsers, stacks and counters dropped", "", ev.ts); break;
    case "demo.started": feed(`Demo run started: ${ev.urls} URLs × ${ev.rounds} rounds`, "", ev.ts); break;
    case "demo.stopped": feed(`Demo run stopped after ${fmt(ev.sent)} requests`, "", ev.ts); break;
    case "demo.paused": feed(`Demo run paused at ${fmt(ev.sent)} requests`, "", ev.ts); break;
    case "demo.resumed": feed(`Demo run resumed`, "", ev.ts); break;
    case "settings.changed": feed(`Settings changed: ${esc((ev.changed || []).join(", ") || "defaults")}`, "", ev.ts); break;
    case "server.started": feed(`Server started (mode ${esc(ev.mode)}, ${ev.keys} keys)`, "", ev.ts); break;
  }
}

function listen() {
  const es = new EventSource("/v1/events?history=60");
  let replay = true;
  const stopReplay = setTimeout(() => { replay = false; }, 600);
  es.onmessage = (m) => {
    try { onEvent(JSON.parse(m.data), replay); } catch (e) { /* ignore bad frames */ }
  };
  es.onerror = () => { replay = true; setTimeout(() => { replay = false; }, 1500); };
  return stopReplay;
}

// ------------------------------------------------------------------ controls
$("demo-btn").addEventListener("click", async () => {
  const running = last && last.demo && last.demo.running;
  try { await api(running ? "/v1/demo/stop" : "/v1/demo/start", {}); } catch (e) { feed("demo: " + esc(e.message), "bad"); }
});
$("reset-btn").addEventListener("click", async () => {
  if (!confirm("Reset: drop every parser, stack and counter?")) return;
  await api("/v1/reset", {});
  $("feed").innerHTML = "";
  $("cards").innerHTML = "";
});
$("mode").addEventListener("change", async (e) => { await api("/v1/settings", { MODE: e.target.value }); settingsLoaded = false; });
$("store-html").addEventListener("change", async (e) => { await api("/v1/settings", { STORE_HTML: e.target.checked }); settingsLoaded = false; });
$("settings-save").addEventListener("click", saveSettings);
$("settings-defaults").addEventListener("click", async () => { await api("/v1/settings", { reset: true }); settingsLoaded = false; $("settings-msg").textContent = "defaults restored"; });
$("cards").addEventListener("click", async (e) => {
  const st = e.target.closest(".star-btn");
  if (st) { e.stopPropagation(); await api("/v1/star", { host: st.dataset.star, on: st.dataset.on !== "1" }); loadCustom(); return; }
  const b = e.target.closest(".brk");
  if (b) { await api(`/v1/keys/${encodeURIComponent(b.dataset.key)}/break`, { check_next: true }); return; }
  const card = e.target.closest(".kcard");
  if (card && card.dataset.key) openInspector(card.dataset.key);
});
$("pause-btn").addEventListener("click", async () => {
  const paused = last && last.demo && last.demo.paused;
  try { await api(paused ? "/v1/demo/resume" : "/v1/demo/pause", {}); } catch (e) { feed("demo: " + esc(e.message), "bad"); }
});

// ------------------------------------------------------------------ request inspector (click a card)
const insp = { key: null, rid: null, timer: null };
const ROUTE_LABEL = { laya: "Laya", parser: "Parser", both: "Both (check)" };

function openInspector(key) {
  insp.key = key; insp.rid = null; insp.check = null;
  $("insp-title").textContent = `${hostOf(key)} · ${TYPE_LABEL[key.split("|")[1]] || ""}`;
  $("insp-detail").innerHTML = `<p class="muted">Click a request to see where it went and what came out.</p>`;
  $("insp").hidden = false;
  loadRequests();
  loadParserCheck(true);
  clearInterval(insp.timer);
  insp.timer = setInterval(loadRequests, 2000);
}

// ------------------------------------------------------------------ parser check (how the active parser was built)
const VERDICT = { ok: ["✓", "ok-y", "confirmed on the screenshot"], wrong: ["✗", "ok-n", "the page shows another value"],
                  missing: ["–", "ok-n", "empty, but the page shows it"], not_shown: ["?", "ok-s", "not visible on the page"] };
const SRC_CLASS = { jsonld: "s-ld", meta: "s-meta", itemprop: "s-meta", dom: "s-dom", endpoint: "s-ep", laya: "s-laya" };

async function loadParserCheck(show) {
  if (!insp.key) return;
  try { insp.check = (await api(`/v1/keys/${encodeURIComponent(insp.key)}`)).parser_check; } catch (e) { insp.check = null; }
  if (show && insp.rid == null) showParserCheck();
}

function shotUrl(p) { return "/shots/" + p.split("/").map(encodeURIComponent).join("/"); }

function srcChip(label) {
  const t = String(label || "").split(":")[0];
  const cls = SRC_CLASS[t] || (label && (label.startsWith("xpath") || label.startsWith("css")) ? "s-dom" : "s-other");
  const short = t === "xpath" || t === "css" ? "dom" : t === "from" ? "price text" : t;
  return `<span class="src ${cls}" title="${esc(label)}">${esc(short || "–")}</span>`;
}

function showParserCheck() {
  const pc = insp.check;
  if (!pc) { $("insp-detail").innerHTML = `<p class="muted">No parser yet: Laya serves this site. Click a request to see it.</p>`; return; }
  const c = pc.checks || {}, v = c.visual || {}, ep = pc.endpoint || {}, vis = pc.visual || {};
  const req = Object.entries(c.required || {}).map(([f, [a, t]]) => `<span class="${a === t ? "ok-y" : "ok-n"}">${esc(f)} ${a}/${t}</span>`).join(" · ");
  const kv = [["Validated on", `${c.n ?? pc.validated_on ?? "–"} requests${c.n_excluded ? ` (+${c.n_excluded} set aside)` : ""}`],
    ["Agreement", c.agreement != null ? `${Math.round(c.agreement * 100)}% of ${c.judged} values` : "–"],
    ["Screenshots", v.judged ? `<span class="${v.ok === v.judged ? "ok-y" : "ok-n"}">${v.ok}/${v.judged} confirmed</span>${v.not_shown ? ` · ${v.not_shown} not visible` : ""}` : "not run"],
    ["Source conflicts", `${c.conflicts ?? 0} of ${c.multi_source_values ?? 0}`],
    ["Backend", ep.platform ? `${esc(ep.platform)}${ep.validated ? ` · <span class="ok-y">recipe validated</span> (${ep.agree}/${ep.judged})` : " · no validated recipe"}` : "–"],
    ["Rollback", pc.rollback_version ? `v${pc.rollback_version}` : "none"]];
  let html = `<div class="det"><h3 style="margin-top:0">Parser v${pc.version} · ${esc(pc.reason || "")} · how it was checked</h3>
    <div class="kv">${kv.map(([a, b]) => `<div><b>${a}</b>${b}</div>`).join("")}</div>
    <p class="muted" style="margin:8px 0 0">Required fields filled / pages that show them: ${req || "–"}</p>`;
  const pages = vis.pages || [];
  if (pages.length) {
    html += `<h3>Screenshots the writer checked (outlined = the element each field came from)</h3><div class="thumbs">` +
      pages.map((p) => {
        const imgs = (p.outlined || []).length ? p.outlined.slice(0, 1) : (p.plain || []).slice(0, 1);
        return `<figure class="thumb"><figcaption><b>${esc(p.letter || "")}</b> ${esc(p.url.replace(/^https?:\/\/[^/]+/, ""))}</figcaption>
          ${imgs.map((src) => `<img src="${shotUrl(src)}" alt="Page ${esc(p.letter || "")}" loading="lazy" data-cap="Page ${esc(p.letter || "")} · ${esc(p.url)}">`).join("")}</figure>`;
      }).join("") + `</div>`;
    const verdicts = vis.verdicts || [];
    const letters = pages.map((p) => p.letter);
    const fields = [...new Set(verdicts.map((x) => x.field))];
    if (verdicts.length) {
      const cell = (f, l) => {
        const x = verdicts.find((y) => y.field === f && y.page === l);
        if (!x) return `<td></td>`;
        const [g, cls, what] = VERDICT[x.verdict] || ["", "", ""];
        const tip = `${what}: ${JSON.stringify(x.value)}${x.shown_value ? ` · shown: ${x.shown_value}` : ""}${x.note ? ` · ${x.note}` : ""}`;
        return `<td class="vd ${cls}" title="${esc(tip)}">${g}</td>`;
      };
      html += `<h3>Verdict per page and field</h3><table class="fc vt"><thead><tr><th>Field</th>${letters.map((l) => `<th>${esc(l)}</th>`).join("")}</tr></thead>
        <tbody>${fields.map((f) => `<tr><td>${esc(f)}</td>${letters.map((l) => cell(f, l)).join("")}</tr>`).join("")}</tbody></table>
        <p class="muted" style="margin:4px 0 0">✓ confirmed · ✗ wrong · – missing · ? not visible on the page (hover for values)</p>`;
    }
  }
  html += `<h3>Fields and their sources (tried in order; Laya fills a field every source left empty)</h3>
    <table class="fc"><thead><tr><th>Field</th><th>Sources</th></tr></thead><tbody>` +
    pc.fields.map((f) => `<tr><td>${esc(f.name)}</td><td class="v">${f.sources.map((s, i) => `${i ? " → " : ""}${srcChip(s.startsWith("dom: ") ? "dom" : s)}<span class="srcd">${esc(s.startsWith("dom: ") ? s.slice(5) : s.split(":").slice(1).join(":"))}</span>`).join("")}${f.fallback === "laya" ? ` → ${srcChip("laya")}` : ""}</td></tr>`).join("") +
    `</tbody></table>`;
  if ((pc.excluded || []).length) html += `<h3>Set aside (not product pages)</h3><ul class="muted">${pc.excluded.map((x) => `<li>${esc(x.url)}: ${esc(x.why)}</li>`).join("")}</ul>`;
  if (pc.monitor && (pc.monitor.skip_laya || []).length) html += `<p class="muted">Live checks leave out ${esc(pc.monitor.skip_laya.join(", "))}: the screenshots and the backend proved Laya wrong there.</p>`;
  $("insp-detail").innerHTML = html + "</div>";
}

$("insp-check").addEventListener("click", () => {
  insp.rid = null;
  for (const x of $("insp-rows").children) x.classList.remove("sel");
  loadParserCheck(true);
});
$("insp-detail").addEventListener("click", (e) => {
  const img = e.target.closest(".thumb img");
  if (!img) return;
  $("lightbox-img").src = img.src;
  $("lightbox-cap").textContent = img.dataset.cap || "";
  $("lightbox").hidden = false;
});
$("lightbox").addEventListener("click", () => { $("lightbox").hidden = true; });
function closeInspector() {
  $("insp").hidden = true; insp.key = null; clearInterval(insp.timer);
}
$("insp-close").addEventListener("click", closeInspector);
$("insp").addEventListener("click", (e) => { if (e.target.id === "insp") closeInspector(); });
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("lightbox").hidden) { $("lightbox").hidden = true; return; }
  if (!$("insp").hidden) closeInspector();
});

async function loadRequests() {
  if (!insp.key) return;
  let d;
  try { d = await api(`/v1/requests?key=${encodeURIComponent(insp.key)}&limit=500`); } catch (e) { return; }
  const k = (last?.keys || []).find((x) => x.key === insp.key);
  const low = last?.settings?.OVERLAP_LOW ?? 0.8;
  $("insp-sub").textContent = `${fmt(d.total)} requests` + (k ? ` · ${STATE_LABEL[k.state] || k.state} · K ${k.k} · parser ${k.parser_version ? "v" + k.parser_version : "none yet"} · Laya ${fmt(k.n_laya)} / parser ${fmt(k.n_parser)}` : "");
  $("insp-rows").innerHTML = d.requests.map((r) => {
    const t = new Date(r.ts * 1000).toLocaleTimeString("en-GB");
    const route = r.route || (r.status === "pending" ? "none" : "error");
    const ov = r.overlap == null ? "" : `<span class="${r.overlap < low ? "ov-bad" : ""}">${Number(r.overlap).toFixed(2)}</span>`;
    return `<tr data-rid="${r.id}" class="${r.id === insp.rid ? "sel" : ""}"><td>${r.id}</td><td>${t}</td>
      <td><span class="rt ${route}">${esc(ROUTE_LABEL[route] || route)}</span></td><td>${r.total_ms ?? ""}</td>
      <td>${r.k ?? ""}</td><td>${r.parser_version ? "v" + r.parser_version : ""}</td><td>${ov}</td></tr>`;
  }).join("");
}
$("insp-rows").addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-rid]");
  if (!tr) return;
  insp.rid = Number(tr.dataset.rid);
  for (const x of $("insp-rows").children) x.classList.toggle("sel", Number(x.dataset.rid) === insp.rid);
  showRequest(insp.rid);
});

function val(v) {
  if (v == null || v === "") return `<span class="ok-s">empty</span>`;
  return esc(typeof v === "object" ? JSON.stringify(v) : v);
}
function jsonPre(o) { return `<pre>${esc(JSON.stringify(o, null, 2))}</pre>`; }

async function showRequest(rid) {
  let d;
  try { d = await api(`/v1/requests/${rid}`); } catch (e) { $("insp-detail").innerHTML = `<p class="ov-bad">${esc(e.message)}</p>`; return; }
  const r = d.request, o = d.outputs || {}, c = d.check;
  const route = r.route || "none";
  const where = { laya: "Laya parsed it (no parser yet, or the parser is being built or repaired)",
                  parser: "The site's parser answered; Laya was not called",
                  both: "Parser answered and Laya ran too, to check the parser (every K-th request)" }[route] || r.status;
  const kv = [["Route", `<span class="rt ${route}">${esc(ROUTE_LABEL[route] || route)}</span>`], ["Total", `${r.total_ms ?? "–"} ms`],
    ["Fetch", `${r.fetch_ms ?? "–"} ms · ${esc(r.fetch_source || "")}${r.credits ? ` · ${r.credits} credit${r.credits > 1 ? "s" : ""}` : ""}`],
    ["Laya", r.laya_ms != null ? `${r.laya_ms} ms` : "–"], ["Parser", r.parser_ms != null ? `${r.parser_ms} ms · v${r.parser_version}` : "–"],
    ["K at the time", r.k ?? "–"], ["Status", esc(r.status) + (r.error ? ` · ${esc(r.error)}` : "")]];
  let html = `<div class="det"><h3 style="margin-top:0">Request #${r.id} · ${new Date(r.ts * 1000).toLocaleString("en-GB")}</h3>
    <div class="url">${esc(r.url)}</div><p class="muted" style="margin:8px 0 0">${esc(where)}</p>
    <div class="kv">${kv.map(([a, b]) => `<div><b>${a}</b>${b}</div>`).join("")}</div>`;
  if (o.response) {
    html += `<h3>Response sent to the client</h3>
      <details open><summary class="muted">POST /v1/scrape → 200 · the JSON body exactly as returned</summary>
      <pre class="resp-json">${esc(JSON.stringify({ data: o.response.data, metadata: o.response.meta }, null, 2))}</pre></details>`;
  }
  if (c) {
    const rows = Object.entries(c.per_field).map(([f, x]) => {
      const ok = x.check ? `<span class="${x.ok ? "ok-y" : "ok-n"}" title="${esc(JSON.stringify(x.sources || {}))}">${x.ok ? "✓" : "✗"} ${esc(x.check)} (Laya not used here)</span>`
        : x.ok === true ? `<span class="ok-y">✓ same</span>` : x.ok === false ? `<span class="ok-n">✗ differs</span>` : `<span class="ok-s">not judged (${esc(x.skipped || "")})</span>`;
      return `<tr><td>${esc(f)}</td><td class="v">${val(x.parser)}</td><td class="v">${val(x.laya)}</td><td>${ok}</td></tr>`;
    }).join("");
    html += `<h3>Check: parser vs Laya · overlap ${Number(c.overlap).toFixed(2)}</h3>
      <table class="fc"><thead><tr><th>Field</th><th>Parser v${c.parser_version}</th><th>Laya</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table>`;
  }
  const lay = o.laya, par = o.parser;
  if (par && par.meta && par.meta.used) {
    const m = par.meta, filled = new Set(m.filled_from_laya || []), miss = new Set(m.missing || []);
    const names = [...new Set([...Object.keys(par.data || {}), ...filled, ...miss])];
    const rows = names.map((f) => {
      const lab = filled.has(f) ? "laya" : m.used[f];
      const v = filled.has(f) ? (lay && lay.data ? lay.data[f] : null) : (par.data || {})[f];
      const served = lab ? `${srcChip(lab)}<span class="srcd">${esc(lab.includes(":") ? lab.split(":").slice(1).join(":") : "")}</span>`
        : (miss.has(f) ? `<span class="ok-n">missing</span>` : `<span class="ok-s">empty (none on the page)</span>`);
      return `<tr><td>${esc(f)}</td><td class="v">${val(v)}</td><td class="v">${served}</td></tr>`;
    }).join("");
    html += `<h3>Which source served each field</h3>
      <table class="fc"><thead><tr><th>Field</th><th>Value</th><th>Served by</th></tr></thead><tbody>${rows}</tbody></table>
      ${miss.size ? `<p class="muted" style="margin:4px 0 0">Missing required fields (every source empty${route === "parser" ? "; Laya did not run on this request" : ""}): ${esc([...miss].join(", "))}</p>` : ""}`;
  }
  if (lay || par) {
    const conf = (x) => x && x.confidence ? Object.fromEntries(Object.entries(x.confidence).filter(([, v]) => v != null)) : null;
    html += `<h3>Output</h3><div class="outs">
      ${par ? `<div><b>Parser v${r.parser_version}</b>${jsonPre(par.data)}</div>` : ""}
      ${lay ? `<div><b>Laya</b>${jsonPre(lay.data)}${conf(lay) ? `<p class="muted" style="margin:6px 0 2px">Laya confidence per field</p>${jsonPre(conf(lay))}` : ""}</div>` : ""}
    </div>`;
  }
  if (d.parser_spec) html += `<details><summary>Parser v${r.parser_version} (written by the writer)</summary>${jsonPre(d.parser_spec)}</details>`;
  $("insp-detail").innerHTML = html + "</div>";
}

listen();
poll();

/* The 2D view: the pipeline as a technical line drawing on grid paper (the Blueprint grammar on the
   neutral ground). Stations are circles with line icons, pages are page shapes, the twelve models are taps on a bus,
   the re-check loop is a dashed hidden edge, N and K are dimension lines. The request travels as a yellow square.
   Implements window.PGViz2D for ui/shared/core.js. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const W = 1200, H = 600, CY = 290;
  const BUS_X = 420, TAP_X0 = 440, TAP_X1 = 616, TAP_GAP = 34;

  function el(tag, attrs, parent) {
    const e = document.createElementNS(NS, tag);
    if (attrs) for (const k in attrs) if (attrs[k] != null) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function txt(parent, cls, x, y, s, extra) { const t = el("text", Object.assign({ class: cls, x, y }, extra || {}), parent); t.textContent = s == null ? "" : s; return t; }
  const clip = (s, n) => { s = String(s == null ? "" : s); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
  function iconInto(parent, name, cx, cy, size) {
    const g = el("g", { class: "nico", transform: `translate(${cx - size / 2},${cy - size / 2}) scale(${size / 24})` }, parent);
    const tmp = document.createElement("div");
    tmp.innerHTML = window.PGIcons ? window.PGIcons.svg(name) : "";
    const svg = tmp.firstChild;
    if (svg) Array.from(svg.childNodes).forEach((c) => g.appendChild(document.importNode(c, true)));
    return g;
  }

  const api = { onNodeClick: null, speed: 1, nodes: {}, edges: {}, models: [], view: null };
  let svg, gGrid, gEdges, gLabels, gNodes, gTokens;
  const tokens = new Map();
  let raf = 0;

  /* geometry: stations (circles), pages (page shapes), blocks (stack, checks) */
  const G = {
    url: { kind: "page", cx: 66, cy: CY, w: 50, h: 64, icon: "url", title: "URL in", sub: "waiting", lab: "below" },
    fetch: { kind: "station", cx: 186, cy: CY, r: 23, icon: "fetch", title: "Fetch", sub: "live fetch", lab: "below" },
    router: { kind: "station", cx: 316, cy: CY, r: 27, icon: "router", title: "Router", sub: "page type?", lab: "below" },
    pick: { kind: "station", cx: 770, cy: CY, r: 23, icon: "pick", title: "Options + pick", sub: "", lab: "below" },
    result: { kind: "page", cx: 900, cy: CY, w: 50, h: 64, icon: "result", title: "Result", sub: "–", lab: "below" },
    parser: { kind: "station", cx: 900, cy: 80, r: 25, icon: "parser", title: "Parser", sub: "not written yet", lab: "right" },
    stack: { kind: "block", cx: 900, cy: 494, w: 168, h: 46, icon: "stack", title: "Sample stack", sub: "0 of 10", lab: "below" },
    writer: { kind: "station", cx: 1100, cy: 494, r: 25, icon: "writer", title: "Parser writer", sub: "Local model", lab: "below" },
    checks: { kind: "block", cx: 1100, cy: CY, w: 168, h: 150, icon: "checks", title: "Checks", sub: "", lab: "top" }
  };
  function tapY(i, n) { return CY + (i - (n - 1) / 2) * TAP_GAP; }
  const A = {
    L: (n) => [n.kind === "station" ? n.cx - n.r : n.x, n.cy], R: (n) => [n.kind === "station" ? n.cx + n.r : n.x + n.w, n.cy],
    T: (n) => [n.cx, n.kind === "station" ? n.cy - n.r : n.y], B: (n) => [n.cx, n.kind === "station" ? n.cy + n.r : n.y + n.h]
  };
  function hcurve(a, b) { const mx = (a[0] + b[0]) / 2; return `M${a[0]},${a[1]} C${mx},${a[1]} ${mx},${b[1]} ${b[0]},${b[1]}`; }
  function vcurve(a, b) { const my = (a[1] + b[1]) / 2; return `M${a[0]},${a[1]} C${a[0]},${my} ${b[0]},${my} ${b[0]},${b[1]}`; }

  function makeNode(id, cfg) {
    const n = Object.assign({ id }, cfg);
    const g = el("g", { class: "node k-" + n.kind + (cfg.cls ? " " + cfg.cls : ""), "data-id": id, tabindex: "0", role: "button", "aria-label": cfg.aria || cfg.title }, gNodes);
    if (n.kind === "station") {
      n.x = n.cx - n.r; n.y = n.cy - n.r; n.w = n.h = 2 * n.r;
      n.focus = el("rect", { class: "focusbox", x: n.x - 8, y: n.y - 8, width: n.w + 16, height: n.h + 16, rx: 6 }, g);
      n.halo = el("circle", { class: "halo", cx: n.cx, cy: n.cy, r: n.r + 7 }, g);
      n.bg = el("circle", { class: "bg", cx: n.cx, cy: n.cy, r: n.r }, g);
      iconInto(g, n.icon, n.cx, n.cy, n.r * 0.95);
    } else if (n.kind === "page") {
      n.x = n.cx - n.w / 2; n.y = n.cy - n.h / 2;
      n.focus = el("rect", { class: "focusbox", x: n.x - 8, y: n.y - 8, width: n.w + 16, height: n.h + 16, rx: 6 }, g);
      const f = 12;
      n.bg = el("path", { class: "bg", d: `M${n.x},${n.y} H${n.x + n.w - f} L${n.x + n.w},${n.y + f} V${n.y + n.h} H${n.x} Z` }, g);
      el("path", { class: "fold", d: `M${n.x + n.w - f},${n.y} V${n.y + f} H${n.x + n.w}` }, g);
      for (let i = 0; i < 4; i++) el("line", { class: "pline", x1: n.x + 9, y1: n.y + 22 + i * 9, x2: n.x + n.w - (i === 3 ? 22 : 9), y2: n.y + 22 + i * 9 }, g);
    } else {
      n.x = n.cx - n.w / 2; n.y = n.cy - n.h / 2;
      n.focus = el("rect", { class: "focusbox", x: n.x - 8, y: n.y - 8, width: n.w + 16, height: n.h + 16, rx: 6 }, g);
      n.bg = el("rect", { class: "bg block", x: n.x, y: n.y, width: n.w, height: n.h, rx: 4 }, g);
    }
    if (n.lab === "below") {
      const ly = (n.kind === "block" ? n.y + n.h : n.y + n.h) + 22;
      n.ttl = txt(g, "ttl", n.cx, ly, cfg.title, { "text-anchor": "middle" });
      n.subEl = txt(g, "sub", n.cx, ly + 17, cfg.sub || "", { "text-anchor": "middle" });
    } else if (n.lab === "right") {
      n.ttl = txt(g, "ttl", n.x + n.w + 14, n.cy - 3, cfg.title);
      n.subEl = txt(g, "sub", n.x + n.w + 14, n.cy + 15, cfg.sub || "");
    } else {
      n.ttl = txt(g, "ttl", n.x, n.y - 12, cfg.title);
      n.subEl = txt(g, "sub", n.x + n.w, n.y - 12, cfg.sub || "", { "text-anchor": "end" });
    }
    n.g = g;
    g.addEventListener("click", () => api.onNodeClick && api.onNodeClick(id));
    g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); api.onNodeClick && api.onNodeClick(id); } });
    api.nodes[id] = n;
    return n;
  }
  function makeEdge(id, cls, label) {
    const p = el("path", { class: "edge " + cls, "data-edge": id }, gEdges);
    const e = { id, p, cls, label: null };
    if (label) e.label = txt(gLabels, "edgelbl " + (label.cls || ""), 0, 0, label.text, { "text-anchor": label.anchor || "middle", "data-tip": label.tip || null, tabindex: label.tip ? "0" : null, role: label.tip ? "img" : null, "aria-label": label.tip ? label.text : null });
    api.edges[id] = e;
    return e;
  }
  function setLabel(e, x, y) { if (e.label) { e.label.setAttribute("x", x); e.label.setAttribute("y", y); } }

  api.build = function (root, models) {
    root.innerHTML = "";
    svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "schematic", role: "group", "aria-label": "The pipeline: URL in, fetch, the router, the twelve Laya models, options and pick, the result, the sample stack, the parser writer, the checks, the parser and Laya's re-check every K-th request", xmlns: NS }, root);
    const defs = el("defs", null, svg);
    const mk = el("marker", { id: "v1-arw", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "8", markerHeight: "8", orient: "auto-start-reverse" }, defs);
    el("path", { d: "M1,1 L9,5 L1,9", class: "arrow" }, mk);
    const tk = el("marker", { id: "v1-tick", viewBox: "0 0 10 10", refX: "5", refY: "5", markerWidth: "9", markerHeight: "9", orient: "auto" }, defs);
    el("path", { d: "M5,0 V10", class: "dimtick" }, tk);
    gGrid = el("g", { class: "grid" }, svg);
    gEdges = el("g", { class: "edges" }, svg);
    gLabels = el("g", { class: "labels" }, svg);
    gNodes = el("g", { class: "nodes" }, svg);
    gTokens = el("g", { class: "tokens", "pointer-events": "none" }, svg);
    api.nodes = {}; api.edges = {};
    api.models = (models || []).filter((m) => m.kind !== "router");

    // title block (drawing frame corner), like a sheet's title box
    const tb = el("g", { class: "titleblock", "data-tip": "titleblock", tabindex: "0", role: "img", "aria-label": "Laya autoparser: one request, left to right" }, gGrid);
    el("rect", { x: 14, y: 14, width: 236, height: 46, rx: 2 }, tb);
    txt(tb, "tb-t", 26, 34, "Laya autoparser");
    txt(tb, "tb-s", 26, 51, "one request, left to right");
    txt(gGrid, "lanelbl", 30, H - 16, "Laya reads the page", { "data-tip": "lane.read", tabindex: "0", role: "img", "aria-label": "Laya reads the page" });
    txt(gGrid, "lanelbl", 712, H - 16, "The learning loop", { "data-tip": "lane.learn", tabindex: "0", role: "img", "aria-label": "The learning loop" });
    el("line", { class: "lanerule", x1: 700, y1: 420, x2: W - 160, y2: 420 }, gGrid);

    for (const id of ["url", "fetch", "router"]) makeNode(id, G[id]);
    api.nodes.router.g.setAttribute("aria-label", "Router: page-type scores");

    // the bus with the model taps
    const n = api.models.length;
    api.bus = el("line", { class: "bus", x1: BUS_X, y1: tapY(0, n) - 10, x2: BUS_X, y2: tapY(n - 1, n) + 10 }, gEdges);
    api.models.forEach((m, i) => {
      const y = tapY(i, n);
      const g = el("g", { class: "node tap", "data-id": "m:" + m.id, tabindex: "0", role: "button", "aria-label": `Laya model: ${m.name}` }, gNodes);
      const nd = { id: "m:" + m.id, kind: "tap", cx: TAP_X0 + 90, cy: y, x: TAP_X0 - 26, y: y - 16, w: TAP_X1 - TAP_X0 + 32, h: 30, g, model: m };
      nd.focus = el("rect", { class: "focusbox", x: nd.x, y: nd.y, width: nd.w, height: nd.h, rx: 4 }, g);
      el("rect", { class: "hit", x: nd.x, y: nd.y, width: nd.w, height: nd.h }, g);
      nd.dot = el("circle", { class: "tapdot", cx: BUS_X, cy: y, r: 4.5 }, g);
      el("line", { class: "tapline", x1: BUS_X + 5, y1: y, x2: TAP_X0 - 4, y2: y }, g);
      nd.ttl = txt(g, "tapname", TAP_X0, y - 3, clip(m.name, 22));
      nd.score = txt(g, "tapscore", TAP_X1, y - 3, "", { "text-anchor": "end" });
      nd.bar0 = el("line", { class: "tapbar0", x1: TAP_X0, y1: y + 7, x2: TAP_X1, y2: y + 7 }, g);
      nd.bar1 = el("line", { class: "tapbar1", x1: TAP_X0, y1: y + 7, x2: TAP_X0, y2: y + 7 }, g);
      g.addEventListener("click", () => api.onNodeClick && api.onNodeClick(nd.id));
      g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); api.onNodeClick && api.onNodeClick(nd.id); } });
      api.nodes[nd.id] = nd;
    });

    for (const id of ["pick", "result", "stack", "writer", "checks", "parser"]) makeNode(id, G[id]);
    api.nodes.pick.g.setAttribute("aria-label", "Options and pick, per field");
    // stack slots and the N dimension line
    const st = api.nodes.stack;
    st.slots = el("g", { class: "slots" }, st.g);
    st.dim = el("g", { class: "dim" }, st.g);
    // checks: four rows
    const ck = api.nodes.checks;
    ck.rows = {};
    [["samples", "Samples"], ["shots", "Screenshots"], ["backend", "Backend referee"], ["laya2", "Laya double check"]].forEach(([k, label]) => {
      const g = el("g", { class: "ckrow" }, ck.g);
      const mark = el("circle", { class: "ckmark", cx: 0, cy: 0, r: 6 }, g);
      const t = txt(g, "cklbl", 14, 4.5, label);
      const s = txt(g, "ckval", 14, 19, "");
      ck.rows[k] = { g, mark, t, s };
    });
    // markup note under fetch, the manual-type chip in place of the router
    const fe = api.nodes.fetch;
    fe.markup = txt(gNodes, "chipnote gone", fe.cx, fe.cy - fe.r - 14, "+ page markup", { "text-anchor": "middle", "data-tip": "markup", tabindex: "0", role: "img", "aria-label": "+ page markup" });
    const ro = api.nodes.router;
    api.manual = el("g", { class: "manual gone", "data-tip": "manual", tabindex: "0", role: "img", "aria-label": "Page type: you pick" }, gNodes);
    el("rect", { class: "manualbox", x: ro.cx - 50, y: ro.cy - 16, width: 100, height: 32, rx: 4 }, api.manual);
    api.manualTxt = txt(api.manual, "manualtxt", ro.cx, ro.cy + 5, "you pick", { "text-anchor": "middle" });
    // writer extras
    const wr = api.nodes.writer;
    wr.sub2 = txt(wr.g, "sub mono", wr.cx, wr.cy + wr.r + 56, "", { "text-anchor": "middle" });
    wr.spin = el("circle", { class: "spin", cx: wr.cx, cy: wr.cy, r: wr.r + 7 }, wr.g);
    // parser: site marks
    const pa = api.nodes.parser;
    pa.dots = el("g", { class: "pdots" }, pa.g);
    // K label on the re-check loop
    api.kbadge = el("g", { class: "kbadge node", tabindex: "0", role: "button", "aria-label": "Laya re-check: K and the next check", "data-id": "kloop" }, gNodes);
    api.kfocus = el("rect", { class: "focusbox", x: -6, y: -6, width: 140, height: 52, rx: 6 }, api.kbadge);
    api.kbg = el("rect", { class: "kb", x: 0, y: 0, width: 128, height: 40, rx: 3 }, api.kbadge);
    api.ktxt = txt(api.kbadge, "ktxt", 10, 17, "K 25", { "text-anchor": "start" });
    api.ktxt2 = txt(api.kbadge, "ktxt2", 10, 32, "", { "text-anchor": "start" });
    api.kbadge.addEventListener("click", () => api.onNodeClick && api.onNodeClick("kloop"));
    api.kbadge.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); api.onNodeClick && api.onNodeClick("kloop"); } });

    // edges
    makeEdge("url-fetch", "main");
    makeEdge("fetch-router", "main");
    api.models.forEach((m) => { makeEdge("in:" + m.id, "fan"); makeEdge("out:" + m.id, "fan"); });
    makeEdge("pick-result", "main");
    makeEdge("router-parser", "fast", { text: "fast path: this site has a parser", cls: "fast", tip: "edge.fast" });
    makeEdge("parser-result", "main");
    makeEdge("parser-pick", "kloop", { text: "re-check", cls: "k", anchor: "start", tip: "edge.recheck" });
    makeEdge("result-stack", "loop", { text: "sample", anchor: "start", tip: "edge.sample" });
    makeEdge("stack-writer", "loop");
    makeEdge("writer-checks", "loop", { text: "new parser", anchor: "start", tip: "edge.newparser" });
    makeEdge("checks-parser", "loop", { text: "goes live", anchor: "start", tip: "edge.golive" });
    ["url-fetch", "fetch-router", "pick-result", "parser-result", "result-stack", "stack-writer", "writer-checks", "checks-parser", "router-parser"].forEach((id) => api.edges[id].p.setAttribute("marker-end", "url(#v1-arw)"));
    api.view = null;
    layout({ router: true, models: {}, manualType: null, markup: false, shots: true, double: { enabled: false }, nLearn: 10, k: 25, provider: "Local model", providerModel: "" });
    setStack(0, 10, null);
  };

  function layout(view) {
    api.view = view;
    const N = api.nodes, E = api.edges;
    const routerOn = !!view.router;
    N.router.g.classList.toggle("gone", !routerOn);
    api.manual.classList.toggle("gone", routerOn);
    if (!routerOn) { api.manualTxt.textContent = "you pick: " + clip(view.manualLabel || "type", 12); api.manual.setAttribute("aria-label", "Page type: you pick " + (view.manualLabel || "a type")); }
    E["url-fetch"].p.setAttribute("d", hcurve(A.R(N.url), A.L(N.fetch)));
    E["fetch-router"].p.setAttribute("d", hcurve(A.R(N.fetch), routerOn ? A.L(N.router) : [N.router.cx - 50, CY]));
    const src = routerOn ? A.R(N.router) : [N.router.cx + 50, CY];
    const n = api.models.length;
    api.models.forEach((m, i) => {
      const nd = N["m:" + m.id];
      const on = view.models[m.id] !== false;
      const y = tapY(i, n);
      nd.g.classList.toggle("off", !on);
      nd.g.setAttribute("aria-label", `Laya model: ${m.name}${on ? "" : " (off)"}`);
      const ein = E["in:" + m.id], eout = E["out:" + m.id];
      ein.p.setAttribute("d", `M${src[0]},${src[1]} H${BUS_X - 14} Q${BUS_X},${src[1]} ${BUS_X},${src[1] + Math.sign(y - src[1]) * Math.min(14, Math.abs(y - src[1]))} V${y} H${TAP_X0 - 4}`);
      eout.p.setAttribute("d", hcurve([TAP_X1 + 8, y], A.L(N.pick)));
      let dim = !on;
      if (!routerOn) dim = dim || (view.manualType && view.manualType !== m.id);
      ein.p.classList.toggle("off", dim); eout.p.classList.toggle("off", dim);
    });
    if (routerOn && api.wasManual) setScores(null, null);
    api.wasManual = !routerOn;
    if (!routerOn) api.models.forEach((m) => {
      const nd = N["m:" + m.id], me = m.id === view.manualType;
      nd.g.classList.toggle("win", me);
      nd.score.textContent = me ? "you picked" : "";
      nd.bar1.setAttribute("x2", me ? TAP_X1 : TAP_X0);
      E["in:" + m.id].p.classList.toggle("win", me);
    });
    // checks: show only the checks that are on
    const ck = N.checks;
    const dm = view.double && view.double.enabled ? view.double.method : null;
    const vis = { samples: true, shots: !!view.shots, backend: dm === "backend" || dm === "both", laya2: dm === "laya" || dm === "both" };
    let row = 0;
    for (const k of ["samples", "shots", "backend", "laya2"]) {
      const r = ck.rows[k];
      r.g.classList.toggle("gone", !vis[k]);
      r.g.setAttribute("transform", `translate(${ck.x + 16},${ck.y + 24 + row * 36})`);
      if (vis[k]) row++;
    }
    ck.h = 24 + row * 36 + 2;
    ck.bg.setAttribute("height", ck.h);
    ck.focus.setAttribute("height", ck.h + 16);
    ck.visible = vis;
    E["pick-result"].p.setAttribute("d", hcurve(A.R(N.pick), A.L(N.result)));
    const f0 = routerOn ? A.T(N.router) : [N.router.cx, CY - 16], p0 = A.L(N.parser);
    E["router-parser"].p.setAttribute("d", `M${f0[0]},${f0[1]} V${p0[1] + 16} Q${f0[0]},${p0[1]} ${f0[0] + 16},${p0[1]} H${p0[0] - 6}`);
    setLabel(E["router-parser"], (f0[0] + p0[0]) / 2 + 40, p0[1] - 12);
    E["parser-result"].p.setAttribute("d", vcurve([N.parser.cx, N.parser.cy + N.parser.r], A.T(N.result)));
    const pb = [N.parser.cx - 16, N.parser.cy + N.parser.r - 6], pk = A.T(N.pick);
    E["parser-pick"].p.setAttribute("d", `M${pb[0]},${pb[1]} C${pb[0] - 40},${pb[1] + 80} ${pk[0]},${pk[1] - 110} ${pk[0]},${pk[1]}`);
    setLabel(E["parser-pick"], 838, 176);
    api.kbadge.setAttribute("transform", `translate(${N.parser.x + N.parser.w + 14},${N.parser.cy + 26})`);
    E["result-stack"].p.setAttribute("d", vcurve([N.result.cx, N.result.y + N.result.h + 40], A.T(N.stack)));
    setLabel(E["result-stack"], N.result.cx + 10, 436);
    E["stack-writer"].p.setAttribute("d", hcurve(A.R(N.stack), A.L(N.writer)));
    E["writer-checks"].p.setAttribute("d", vcurve(A.T(N.writer), [N.checks.cx, N.checks.y + N.checks.h]));
    setLabel(E["writer-checks"], N.writer.cx + 10, (N.writer.cy - N.writer.r + N.checks.y + N.checks.h) / 2 + 4);
    const ct = A.T(N.checks), pr = A.R(N.parser);
    E["checks-parser"].p.setAttribute("d", `M${ct[0]},${ct[1] - 22} V${pr[1] + 18} Q${ct[0]},${pr[1]} ${ct[0] - 18},${pr[1]} H${pr[0] + 132}`);
    E["checks-parser"].label.setAttribute("text-anchor", "start");
    setLabel(E["checks-parser"], ct[0] + 8, (ct[1] + pr[1]) / 2 + 26);
    N.fetch.markup.classList.toggle("gone", !view.markup);
    N.writer.subEl.textContent = clip(view.provider || "–", 20);
    if (!api.wset) N.writer.sub2.textContent = clip(view.providerModel || "", 24);
    if (!api.kSet) api.setKLabel(`K ${view.k || "?"} · no parser yet`, null);
    if (api.stackSite == null) setStack(0, view.nLearn || 10, null);
    else setStack(api.stackN || 0, api.stackNN || view.nLearn || 10, api.stackSiteObj);
  }
  api.apply = function (view) { layout(view); };

  function setSub(id, s) { const n = api.nodes[id]; if (n && n.subEl) n.subEl.textContent = s; }
  function flash(id) {
    const n = api.nodes[id]; if (!n) return;
    n.g.classList.remove("flash"); void n.g.getBBox(); n.g.classList.add("flash");
  }
  function setState(id, cls, on) { const n = api.nodes[id]; if (n) n.g.classList.toggle(cls, on); }

  function setStack(n, N, site) {
    const st = api.nodes.stack;
    api.stackN = n;
    st.slots.innerHTML = ""; st.dim.innerHTML = "";
    const per = Math.min(N, 12), size = 9, gap = 3.6;
    const rows = Math.ceil(Math.min(N, 24) / per);
    const width = per * size + (per - 1) * gap;
    const x0 = st.cx - width / 2, y0 = st.y + st.h / 2 - (rows * (size + gap) - gap) / 2;
    if (N <= 24) {
      for (let i = 0; i < N; i++) {
        const r = Math.floor(i / per), c = i % per;
        el("rect", { class: "slot" + (i < n ? " full" : ""), x: x0 + c * (size + gap), y: y0 + r * (size + gap), width: size, height: size, rx: 1 }, st.slots);
      }
    } else {
      el("rect", { class: "slot", x: st.x + 14, y: st.cy - 4, width: st.w - 28, height: 8 }, st.slots);
      el("rect", { class: "slot full", x: st.x + 14, y: st.cy - 4, width: Math.max(0, Math.min(1, n / N)) * (st.w - 28), height: 8 }, st.slots);
    }
    // dimension line: N = start of the writer
    const dy = st.y - 12;
    el("line", { class: "dimline", x1: st.x + 6, y1: dy, x2: st.x + st.w - 6, y2: dy, "marker-start": "url(#v1-tick)", "marker-end": "url(#v1-tick)" }, st.dim);
    txt(st.dim, "dimtxt", st.x + 8, dy - 6, `N = ${N}`);
    const more = Math.max(0, n - N);
    if (more) txt(st.slots, "dimtxt", st.x + st.w - 6, st.y + st.h - 6, `+${more}`, { "text-anchor": "end" });
    st.subEl.textContent = (site ? clip(site.host, 18) + " · " : "") + (more ? `${N} of ${N} + ${more}` : `${n} of ${N}`);
  }
  api.setStack = function (site, n, N) {
    api.stackSite = site ? site.key : null; api.stackSiteObj = site || null; api.stackNN = site ? N : null;
    setStack(n, N, site);
  };
  function setScores(scores, win) {
    api.lastWin = win;
    api.models.forEach((m) => {
      const nd = api.nodes["m:" + m.id];
      const s = scores && scores[m.id] != null ? +scores[m.id] : 0;
      api.edges["in:" + m.id].p.classList.toggle("win", m.id === win);
      api.edges["out:" + m.id].p.classList.toggle("win", m.id === win);
      nd.g.classList.toggle("win", m.id === win);
      nd.bar1.setAttribute("x2", (TAP_X0 + (TAP_X1 - TAP_X0) * Math.max(0, Math.min(1, s))).toFixed(1));
      nd.score.textContent = scores && scores[m.id] != null && (s >= 0.01 || m.id === win) ? s.toFixed(2) : "";
    });
  }
  api.clearScores = function () { setScores(null, null); };
  api.setScores = setScores;
  api.checkChip = function (k, state, detail) {
    const r = api.nodes.checks.rows[k]; if (!r) return;
    r.g.classList.remove("ok", "bad", "run", "na");
    if (state) r.g.classList.add(state);
    const word = { ok: "pass", bad: "fail", na: "not run" }[state];
    r.s.textContent = word ? (detail && detail !== word && detail !== "not run" ? `${word} · ${detail}` : word) : (detail || "");
  };
  api.parserSites = function (sites) {
    const pa = api.nodes.parser;
    pa.dots.innerHTML = "";
    sites.slice(0, 8).forEach((s, i) => {
      const g = el("g", { class: "pmark m" + (s.idx % 6), transform: `translate(${pa.x + pa.w + 66 + i * 16},${pa.cy - 14})` }, pa.dots);
      const tmp = document.createElement("div"); tmp.innerHTML = window.PGIcons.mark(s.idx, 11);
      Array.from(tmp.firstChild.childNodes).forEach((c) => g.appendChild(document.importNode(c, true)));
    });
  };

  /* ---------- tokens ---------- */
  function edgeFor(from, to) {
    const E = api.edges;
    if (E[from + "-" + to]) return { e: E[from + "-" + to], rev: false };
    if (E[to + "-" + from]) return { e: E[to + "-" + from], rev: true };
    if (to.startsWith("m:")) return { e: E["in:" + to.slice(2)], rev: false };
    if (from.startsWith("m:") && to === "pick") return { e: E["out:" + from.slice(2)], rev: false };
    return null;
  }
  function makeToken(rid, site, kind) {
    const g = el("g", { class: "tokg tk-" + (kind || "req") }, gTokens);
    const trail = [];
    for (let i = 0; i < 3; i++) trail.push(el("rect", { class: "trail", width: 7 - i * 2, height: 7 - i * 2, opacity: (0.5 - i * 0.15).toFixed(2) }, g));
    const size = kind === "bundle" || kind === "repair" ? 14 : 11;
    const head = el("rect", { class: "head", width: size, height: size, rx: kind === "check" ? size / 2 : 1.5 }, g);
    const t = { rid, g, head, trail, size, kind, queue: [], hop: null, at: null, pos: null, dieAt: 0 };
    tokens.set(rid, t);
    if (tokens.size > 14) killToken(tokens.keys().next().value, true);
    return t;
  }
  function killToken(rid, now) {
    const t = tokens.get(rid); if (!t) return;
    if (now) { if (t.hop && t.hop.e) t.hop.e.p.classList.remove("hot"); t.g.remove(); tokens.delete(rid); return; }
    t.dieAt = performance.now() + 500 / api.speed; kick();
  }
  function anchorOf(nodeId) {
    const n = api.nodes[nodeId]; if (!n) return null;
    if (nodeId.startsWith("m:")) return [TAP_X0 - 4, n.cy];
    if (nodeId === "checks") return [n.cx, n.y + n.h];
    return [n.cx, n.cy];
  }
  function placeAt(t, nodeId) { const p = anchorOf(nodeId); if (!p) return; t.at = nodeId; t.pos = p; draw(t, p, [p, p, p]); }
  function draw(t, p, trailPts) {
    t.head.setAttribute("x", (p[0] - t.size / 2).toFixed(1)); t.head.setAttribute("y", (p[1] - t.size / 2).toFixed(1));
    t.trail.forEach((r, i) => { const q = trailPts[i] || p; const s = +r.getAttribute("width"); r.setAttribute("x", (q[0] - s / 2).toFixed(1)); r.setAttribute("y", (q[1] - s / 2).toFixed(1)); });
  }
  api.go = function (rid, path, site, kind) {
    let t = tokens.get(rid);
    if (!t) { t = makeToken(rid, site, kind); placeAt(t, path[0]); }
    t.dieAt = 0;
    let from = t.queue.length ? t.queue[t.queue.length - 1].to : (t.hop ? t.hop.to : t.at);
    for (const to of path) {
      if (to === from) continue;
      const ef = edgeFor(from, to);
      t.queue.push(ef ? { from, to, e: ef.e, rev: ef.rev } : { from, to, jump: true });
      from = to;
    }
    kick();
    return t;
  };
  api.done = function (rid) { const t = tokens.get(rid); if (t) { t.finish = true; kick(); } };
  function kick() { if (!raf) raf = requestAnimationFrame(tick); }
  function tick(now) {
    raf = 0;
    let alive = false;
    const reduced = window.PG && window.PG.reduced();
    for (const [rid, t] of tokens) {
      if (!t.hop && t.queue.length) {
        const h = t.queue.shift();
        if (h.jump || !h.e || h.e.p.classList.contains("gone") || reduced) { placeAt(t, h.to); flash(h.to); continue; }
        const len = h.e.p.getTotalLength();
        const dur = Math.max(160, Math.min(560, len * 1.1)) / api.speed / (t.queue.length > 1 ? 2 : 1);
        t.hop = Object.assign({ t0: now, dur, len }, h);
        h.e.p.classList.add("hot");
      }
      if (t.hop) {
        const h = t.hop;
        const u = Math.min(1, (now - h.t0) / h.dur);
        const ease = u < 0.5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2;
        const at = (k) => { let v = Math.max(0, Math.min(1, k)); v = h.rev ? 1 - v : v; const pt = h.e.p.getPointAtLength(v * h.len); return [pt.x, pt.y]; };
        const p = at(ease);
        draw(t, p, [at(ease - 0.05), at(ease - 0.1), at(ease - 0.15)]);
        if (u >= 1) { h.e.p.classList.remove("hot"); t.hop = null; t.at = h.to; t.pos = p; flash(h.to); }
        alive = true;
      } else if (t.finish && !t.queue.length && !t.dieAt) t.dieAt = now + 650 / api.speed;
      if (t.dieAt && !t.hop && !t.queue.length) {
        const left = t.dieAt - now;
        if (left <= 0) { t.g.remove(); tokens.delete(rid); continue; }
        t.g.setAttribute("opacity", Math.min(1, left / 400).toFixed(2));
        alive = true;
      } else if (t.queue.length) alive = true;
    }
    if (alive) kick();
  }

  api.reset = function () {
    for (const [rid] of tokens) killToken(rid, true);
    api.clearScores();
    api.kSet = false; api.wset = false;
    Object.values(api.nodes).forEach((n) => n.g.classList.remove("active", "warn", "err", "serving", "flash"));
    setSub("url", "waiting"); setSub("router", "page type?"); setSub("pick", ""); setSub("result", "–");
    setSub("parser", "not written yet"); setSub("fetch", api.view && api.view.fetchMode === "replay" ? "stored pages" : "live fetch");
    ["samples", "shots", "backend", "laya2"].forEach((k) => api.checkChip(k, null, ""));
    api.writer(false, null);
    api.parserSites([]);
    api.stackSite = null; api.stackSiteObj = null;
    if (api.view) layout(api.view);
  };
  api.writer = function (working, text) {
    const wr = api.nodes.writer; if (!wr) return;
    wr.g.classList.toggle("working", !!working);
    if (text) { wr.sub2.textContent = clip(text, 26); api.wset = true; }
    else if (!working && !api.wset && api.view) wr.sub2.textContent = clip(api.view.providerModel || "", 24);
  };
  api.setKLabel = function (text) {
    const parts = String(text || "").split(" · ");
    api.ktxt.textContent = parts[0] || "";
    api.ktxt2.textContent = parts.slice(1).join(" · ");
    let w = 100;
    try { w = Math.max(api.ktxt.getComputedTextLength(), api.ktxt2.getComputedTextLength()); } catch (_) {}
    api.kbg.setAttribute("width", Math.ceil(w + 20));
    api.kfocus.setAttribute("width", Math.ceil(w + 32));
  };
  api.setK = function (k, pulse, toGo) {
    api.kSet = true;
    let t = "K " + k;
    t += toGo == null ? "" : toGo <= 1 ? " · Laya checks the next one" : ` · next check in ${toGo}`;
    api.setKLabel(t);
    if (pulse) { api.kbadge.classList.remove("pulse"); void api.kbadge.getBBox(); api.kbadge.classList.add("pulse"); }
  };
  api.select = function (id) {
    Object.values(api.nodes).forEach((n) => n.g.classList.toggle("sel", n.id === id));
    api.kbadge.classList.toggle("sel", id === "kloop");
  };
  api.focusNode = function (id) {
    const g = id === "kloop" ? api.kbadge : (api.nodes[id] && api.nodes[id].g);
    if (g && g.focus) g.focus({ preventScroll: true });
  };
  api.event = function () {};
  api.setSub = setSub; api.flash = flash; api.setState = setState;
  window.PGViz2D = api;
})();

/* The 3D view: the pipeline as an isometric scene (the Scrape.do Isometric theme on the neutral ground).
   Every object is a thing you can name (the rule of 18 Dec: shapes that resemble their element, no generic cubes):
   a stack of browser windows (URL in), a globe over a download tray (fetch), a network router (router), eleven small
   objects for the page types (a shopping bag, a house, a clipboard list, a newspaper, a briefcase, a car, a hotel, a shop
   with an awning, a speech bubble with a star, a calendar, two speech bubbles), a tray of option cards with one lifted
   and checked (options + pick), a data card with { } (result), a conveyor press with the lightning mark (parser), an
   inspection gate with check lamps (checks), a paper tray filling with pages (sample stack), a typewriter writing
   code (parser writer) and a magnifier on a loop (Laya re-check). Matte faces toned by their direction, hairline
   edges, flat 2D labels. The request is a small yellow page. Implements window.PGViz3D for ui/shared/core.js. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const U = 54, CX = 100, CY = 70;               // tile size and screen offset
  const C30 = Math.cos(Math.PI / 6), S30 = 0.5;
  const P = (x, y, z) => [CX + (x - y) * C30 * U, CY + (x + y) * S30 * U - (z || 0) * U];
  const W = 1000, H = 600;
  const clip = (s, n) => { s = String(s == null ? "" : s); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
  function el(tag, attrs, parent) {
    const e = document.createElementNS(NS, tag);
    if (attrs) for (const k in attrs) if (attrs[k] != null) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  const pts = (arr) => arr.map((p) => p[0].toFixed(1) + "," + p[1].toFixed(1)).join(" ");
  function railPath(list) { return list.map((q, i) => (i ? "L" : "M") + P(q[0], q[1], 0).map((v) => v.toFixed(1)).join(",")).join(" "); }

  /* ---------- a small isometric kit ----------
     The viewer looks along (-1, -1, -1): a face is drawn when its outward normal points toward (1, 1, 1). Its tone
     (s0 lightest .. s4 darkest) comes from its direction against a light from above and the left; its colour family
     from its material class (m-w matte white, m-d dark trim, m-g glass, m-i indigo); CSS has both themes. */
  const VIEW = [1, 1, 1];
  const LIGHT = (() => { const l = Math.hypot(0.25, 0.45, 0.86); return [0.25 / l, 0.45 / l, 0.86 / l]; })();
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
  const scl = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const unit = (a) => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
  const PP = (q) => P(q[0], q[1], q[2]);
  const toneOf = (n) => { const b = dot(n, LIGHT); return b >= 0.78 ? 0 : b >= 0.6 ? 1 : b >= 0.42 ? 2 : b >= 0.2 ? 3 : 4; };
  function face(g, q3, n, mat, cls) {
    if (dot(n, VIEW) <= 1e-6) return null;
    return el("polygon", { class: `f ${mat || "m-w"} s${toneOf(n)}${cls ? " " + cls : ""}`, points: pts(q3.map(PP)) }, g);
  }
  /* an axis-aligned block (the top and the +x and +y faces) */
  function blk(g, x, y, z, w, d, h, mat, cls) {
    const b = el("g", { class: "part" + (cls ? " " + cls : "") }, g);
    face(b, [[x, y + d, z], [x + w, y + d, z], [x + w, y + d, z + h], [x, y + d, z + h]], [0, 1, 0], mat, "fy");
    face(b, [[x + w, y, z], [x + w, y + d, z], [x + w, y + d, z + h], [x + w, y, z + h]], [1, 0, 0], mat, "fx");
    face(b, [[x, y, z + h], [x + w, y, z + h], [x + w, y + d, z + h], [x, y + d, z + h]], [0, 0, 1], mat, "ft");
    return b;
  }
  /* a 2D profile (u, v) in the plane o + u*Ua + v*Va (unit axes), extruded by the vector E (perpendicular to it) */
  function prism(g, prof, o, Ua, Va, E, mat, cls) {
    const b = el("g", { class: "part" + (cls ? " " + cls : "") }, g);
    let area = 0;
    prof.forEach((p, i) => { const q = prof[(i + 1) % prof.length]; area += p[0] * q[1] - q[0] * p[1]; });
    const sg = area > 0 ? 1 : -1;
    const at = (p, k) => [o[0] + Ua[0] * p[0] + Va[0] * p[1] + (k ? E[0] : 0), o[1] + Ua[1] * p[0] + Va[1] * p[1] + (k ? E[1] : 0), o[2] + Ua[2] * p[0] + Va[2] * p[1] + (k ? E[2] : 0)];
    const sides = [];
    for (let i = 0; i < prof.length; i++) {
      const a = prof[i], c = prof[(i + 1) % prof.length];
      const n = unit(add(scl(Ua, sg * (c[1] - a[1])), scl(Va, -sg * (c[0] - a[0]))));
      if (dot(n, VIEW) <= 1e-6) continue;
      const q = [at(a, 0), at(c, 0), at(c, 1), at(a, 1)];
      sides.push({ q, n, d: dot(add(add(q[0], q[1]), add(q[2], q[3])), VIEW) });
    }
    sides.sort((s, t) => s.d - t.d);
    sides.forEach((s) => face(b, s.q, s.n, mat, "side"));
    let cn = unit(cross(Ua, Va)); if (dot(cn, E) < 0) cn = scl(cn, -1);
    const front = dot(cn, VIEW) > 0;
    b.capFace = face(b, prof.map((p) => at(p, front ? 1 : 0)), front ? cn : scl(cn, -1), mat, "cap");
    return b;
  }
  function hull(p2) {
    const s = p2.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const cr = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
    const lo = [], up = [];
    s.forEach((p) => { while (lo.length >= 2 && cr(lo[lo.length - 2], lo[lo.length - 1], p) <= 0) lo.pop(); lo.push(p); });
    s.slice().reverse().forEach((p) => { while (up.length >= 2 && cr(up[up.length - 2], up[up.length - 1], p) <= 0) up.pop(); up.push(p); });
    return lo.slice(0, -1).concat(up.slice(0, -1));
  }
  /* a cylinder from the centre of its base along a vector: smooth bands of tone, the visible cap, one outline */
  function cyl(g, base, axis, r, mat, cls, seg) {
    seg = seg || 28;
    const A = unit(axis);
    const ref = Math.abs(A[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
    const Ua = unit(cross(A, ref)), Va = cross(A, Ua);
    const ring = (k) => { const out = []; for (let i = 0; i < seg; i++) { const t = i / seg * Math.PI * 2; out.push(add(add(base, k ? axis : [0, 0, 0]), add(scl(Ua, r * Math.cos(t)), scl(Va, r * Math.sin(t))))); } return out; };
    const r0 = ring(0), r1 = ring(1);
    const b = el("g", { class: "part cyl" + (cls ? " " + cls : "") }, g);
    const vis = [], tone = [];
    for (let i = 0; i < seg; i++) { const t = (i + 0.5) / seg * Math.PI * 2; const n = add(scl(Ua, Math.cos(t)), scl(Va, Math.sin(t))); vis.push(dot(n, VIEW) > 1e-6); tone.push(toneOf(n)); }
    let start = vis.findIndex((v, i) => v && !vis[(i - 1 + seg) % seg]); if (start < 0) start = 0;
    const bands = []; let cur = null;
    for (let k = 0, i = start; k < seg; k++, i = (i + 1) % seg) {
      if (!vis[i]) { if (cur) { bands.push(cur); cur = null; } continue; }
      if (!cur || cur.s !== tone[i]) { if (cur) bands.push(cur); cur = { s: tone[i], idx: [] }; }
      cur.idx.push(i);
    }
    if (cur) bands.push(cur);
    const strip = (idx) => { const last = (idx[idx.length - 1] + 1) % seg; return idx.map((j) => r0[j]).concat([r0[last]]).concat(idx.map((j) => r1[j]).concat([r1[last]]).reverse()); };
    const all = [].concat(...bands.map((bd) => bd.idx));
    if (all.length) el("polygon", { class: `f sm ${mat || "m-w"} s2`, points: pts(strip(all.sort((a, c) => ((a - start + seg) % seg) - ((c - start + seg) % seg))).map(PP)) }, b);
    bands.forEach((bd) => el("polygon", { class: `f sm ${mat || "m-w"} s${bd.s}`, points: pts(strip(bd.idx).map(PP)) }, b));
    const capFront = dot(A, VIEW) > 0;
    b.capFace = face(b, capFront ? r1 : r0, capFront ? A : scl(A, -1), mat, "cap");
    el("polygon", { class: "ol", points: pts(hull(r0.concat(r1).map(PP))) }, b);
    b.cap = { c: capFront ? add(base, axis) : base, Ua, Va };
    return b;
  }
  /* shapes drawn on a plane: local (u, v) in tiles maps to o + u*A + v*B */
  function decal(g, o, A, B, cls) {
    const p0 = PP(o), pa = PP(add(o, A)), pb = PP(add(o, B));
    return el("g", { class: "dec" + (cls ? " " + cls : ""), "aria-hidden": "true", transform: `matrix(${(pa[0] - p0[0]).toFixed(3)} ${(pa[1] - p0[1]).toFixed(3)} ${(pb[0] - p0[0]).toFixed(3)} ${(pb[1] - p0[1]).toFixed(3)} ${p0[0].toFixed(2)} ${p0[1].toFixed(2)})` }, g);
  }
  const R2 = (g, x, y, w, h, cls, rx) => el("rect", { class: cls, x: +x.toFixed(4), y: +y.toFixed(4), width: +w.toFixed(4), height: +h.toFixed(4), rx: rx || null }, g);
  const C2 = (g, x, y, r, cls) => el("circle", { class: cls, cx: x, cy: y, r }, g);
  const L2 = (g, x1, y1, x2, y2, cls) => el("line", { class: cls || "line", x1, y1, x2, y2 }, g);
  const D2 = (g, d, cls) => el("path", { class: cls, d }, g);
  const T2 = (g, x, y, s, size, cls) => { const t = el("text", { class: cls || "glyph", x, y, "font-size": size }, g); t.textContent = s; return t; };
  /* faces of a block, for decals: the +y face (u along +x, v down), the +x face (u along -y, v down), the top */
  const onY = (g, x, y, ztop) => decal(g, [x, y, ztop], [1, 0, 0], [0, 0, -1]);
  const onX = (g, x, y, ztop) => decal(g, [x, y, ztop], [0, -1, 0], [0, 0, -1]);
  const onTop = (g, x, y, z) => decal(g, [x, y, z], [1, 0, 0], [0, 1, 0]);
  /* a line through 3D points (handles, cables) */
  const line3 = (g, list, cls) => el("path", { class: cls || "hdl", d: list.map((q, i) => (i ? "L" : "M") + PP(q).map((v) => v.toFixed(1)).join(",")).join(" ") }, g);
  const arc3 = (c, rx, rz, along, a0, a1, n) => { const out = []; for (let i = 0; i <= n; i++) { const t = a0 + (a1 - a0) * i / n; out.push(add(c, add(scl(along, rx * Math.cos(t)), [0, 0, rz * Math.sin(t)]))); } return out; };
  function roundRect(x0, y0, x1, y1, r, k) {
    k = k || 4;
    const out = [];
    const corner = (cx, cy, a0) => { for (let i = 0; i <= k; i++) { const t = a0 + i / k * Math.PI / 2; out.push([cx + r * Math.cos(t), cy + r * Math.sin(t)]); } };
    corner(x1 - r, y0 + r, -Math.PI / 2); corner(x1 - r, y1 - r, 0); corner(x0 + r, y1 - r, Math.PI / 2); corner(x0 + r, y0 + r, Math.PI);
    return out;
  }
  function bubble(x0, y0, x1, y1, r, tail) {
    // a speech bubble: a rounded rectangle (v up) with a tail [base u0, base u1, tip u, tip v] on its bottom edge
    const rr = roundRect(x0, y0, x1, y1, r, 3);
    const out = [];
    rr.forEach((p, i) => {
      out.push(p);
      if (i === rr.length - 1) { out.push([tail[0], y0], [tail[2], tail[3]], [tail[1], y0]); }
    });
    return out;
  }
  const star = (cx, cy, ro, ri) => { const out = []; for (let i = 0; i < 10; i++) { const t = Math.PI / 2 + i * Math.PI / 5; const r = i % 2 ? ri : ro; out.push([cx + r * Math.cos(t), cy + r * Math.sin(t)]); } return out; };
  const pathOf = (list) => list.map((p, i) => (i ? "L" : "M") + p[0].toFixed(4) + "," + p[1].toFixed(4)).join(" ") + " Z";
  function tray(g, x, y, w, d, hf, hn, t, inner) {
    const out = { far: el("g", { class: "tray-far" }, g) };
    blk(out.far, x, y, 0, t, d, hf); blk(out.far, x, y, 0, w, t, hf);
    blk(out.far, x + t, y + t, 0, w - 2 * t, d - 2 * t, 0.03);
    out.inner = el("g", { class: "tray-in" }, g);
    if (inner) inner(out.inner);
    out.near = el("g", { class: "tray-near" }, g);
    blk(out.near, x + w - t, y, 0, t, d, hn); blk(out.near, x, y + d - t, 0, w, t, hn);
    return out;
  }
  function sphere(g, c, r, cls) {
    const ctr = PP(c), R = r * U * Math.sqrt(1.5);
    const b = el("g", { class: "part sph" + (cls ? " " + cls : "") }, g);
    const id = "v3sph" + Math.round(ctr[0]) + "_" + Math.round(ctr[1]);
    const cp = el("clipPath", { id }, svgDefs); el("circle", { cx: ctr[0].toFixed(1), cy: ctr[1].toFixed(1), r: R.toFixed(1) }, cp);
    el("circle", { class: "f m-g s3", cx: ctr[0].toFixed(1), cy: ctr[1].toFixed(1), r: R.toFixed(1) }, b);
    el("circle", { class: "f m-g s0 sm", cx: (ctr[0] - R * 0.22).toFixed(1), cy: (ctr[1] - R * 0.26).toFixed(1), r: (R * 0.92).toFixed(1), "clip-path": `url(#${id})` }, b);
    // the grid of the globe: parallels and meridians, front halves only
    const lines = [];
    [-0.5, 0, 0.5].forEach((lat) => { const rr = r * Math.cos(lat), z = c[2] + r * Math.sin(lat); const q = []; for (let i = 0; i <= 48; i++) { const t = i / 48 * Math.PI * 2; q.push([c[0] + rr * Math.cos(t), c[1] + rr * Math.sin(t), z]); } lines.push(q); });
    [0, Math.PI / 3, 2 * Math.PI / 3].forEach((lon) => { const q = []; for (let i = 0; i <= 48; i++) { const t = i / 48 * Math.PI * 2; q.push([c[0] + r * Math.cos(t) * Math.cos(lon), c[1] + r * Math.cos(t) * Math.sin(lon), c[2] + r * Math.sin(t)]); } lines.push(q); });
    lines.forEach((q) => {
      let d = "", on = false;
      q.forEach((p) => { const front = dot(add(p, scl(c, -1)), VIEW) > 0; if (front) { d += (on ? "L" : "M") + PP(p).map((v) => v.toFixed(1)).join(","); } on = front; });
      if (d) el("path", { class: "globeln", d }, b);
    });
    el("circle", { class: "ol", cx: ctr[0].toFixed(1), cy: ctr[1].toFixed(1), r: R.toFixed(1) }, b);
    return b;
  }
  let svgDefs = null;

  /* ---------- the eleven page types, about half a tile each; (x, y) is the centre of the footprint ---------- */
  const MODEL_SHAPES = {
    ecommerce_product(g, x, y) { // a shopping bag: two rope handles, a folded top, a price tag on a string
      const top = 0.42;
      line3(g, arc3([x - 0.025, y - 0.06, top], 0.1, 0.15, [1, 0, 0], Math.PI, 0, 16), "hdl thin");
      blk(g, x - 0.19, y - 0.1, 0, 0.38, 0.2, top);
      const s = onY(g, x - 0.19, y + 0.1, top); L2(s, 0.0, 0.05, 0.38, 0.05, "line thin");
      const sx = onX(g, x + 0.19, y + 0.1, top); D2(sx, "M0.1,0 L0.07,0.08 L0.07,0.42 M0.1,0 L0.13,0.08 L0.13,0.42", "line thin");
      line3(g, arc3([x + 0.025, y + 0.06, top], 0.1, 0.15, [1, 0, 0], Math.PI, 0, 16), "hdl thin");
      const tg = onY(g, x - 0.19, y + 0.1, top);
      D2(tg, "M0.29,-0.12 L0.31,0.07", "string");
      D2(tg, "M0.26,0.07 L0.36,0.07 L0.36,0.19 L0.31,0.24 L0.26,0.19 Z", "tag"); C2(tg, 0.31, 0.105, 0.013, "punch");
    },
    real_estate_listing(g, x, y) { // a house: walls with a gable, a dark roof, a door, windows, a chimney
      prism(g, [[-0.18, 0], [0.18, 0], [0.18, 0.22], [0, 0.37], [-0.18, 0.22]], [x, y - 0.16, 0], [1, 0, 0], [0, 0, 1], [0, 0.32, 0], "m-w");
      const fy = onY(g, x - 0.18, y + 0.16, 0.22); R2(fy, 0.05, 0.08, 0.08, 0.14, "ink", 0.01); R2(fy, 0.2, 0.06, 0.1, 0.08, "glass"); L2(fy, 0.25, 0.06, 0.25, 0.14, "line thin"); L2(fy, 0.2, 0.1, 0.3, 0.1, "line thin");
      const fx = onX(g, x + 0.18, y + 0.16, 0.22); R2(fx, 0.05, 0.06, 0.09, 0.08, "glass"); R2(fx, 0.18, 0.06, 0.09, 0.08, "glass");
      prism(g, [[-0.25, 0.16], [0, 0.4], [0.25, 0.16], [0.25, 0.12], [0, 0.36], [-0.25, 0.12]], [x, y - 0.2, 0], [1, 0, 0], [0, 0, 1], [0, 0.4, 0], "m-d", "roof");
      blk(g, x + 0.05, y - 0.13, 0.3, 0.06, 0.06, 0.13, "m-w");
    },
    listing_page(g, x, y) { // a clipboard holding a list: a dark board, a sheet with bulleted rows, a clip
      blk(g, x - 0.22, y - 0.06, 0, 0.44, 0.14, 0.035);
      blk(g, x - 0.2, y - 0.02, 0.035, 0.4, 0.05, 0.5, "m-d", "board");
      const f = onY(g, x - 0.2, y + 0.03, 0.535);
      R2(f, 0.035, 0.07, 0.33, 0.41, "paper clip-paper");
      for (let r = 0; r < 4; r++) { const v = 0.16 + r * 0.085; C2(f, 0.085, v, 0.02, "ink"); L2(f, 0.13, v, r % 2 ? 0.27 : 0.32, v, "line"); }
      blk(g, x - 0.08, y - 0.035, 0.5, 0.16, 0.08, 0.075, "m-w", "clip");
    },
    news_article(g, x, y) { // a newspaper: a page folded behind, a black masthead reading NEWS, a headline, a photo, columns
      blk(g, x - 0.19, y - 0.09, 0, 0.5, 0.03, 0.47);
      blk(g, x - 0.26, y - 0.04, 0, 0.52, 0.04, 0.45);
      const f = onY(g, x - 0.26, y, 0.45);
      R2(f, 0.025, 0.025, 0.47, 0.13, "ink");
      const t = el("text", { class: "glyph mast", x: 0.26, y: 0.13, "font-size": 0.12, "text-anchor": "middle" }, f); t.textContent = "NEWS";
      L2(f, 0.03, 0.2, 0.49, 0.2, "line bold");
      R2(f, 0.03, 0.24, 0.19, 0.12, "glass");
      [0.25, 0.29, 0.33].forEach((v) => L2(f, 0.26, v, 0.49, v, "line thin"));
      [0.39, 0.42].forEach((v) => { L2(f, 0.03, v, 0.22, v, "line thin"); L2(f, 0.26, v, 0.49, v, "line thin"); });
    },
    job_posting(g, x, y) { // a briefcase: body, handle, latches
      blk(g, x - 0.23, y - 0.085, 0, 0.46, 0.17, 0.3);
      prism(g, [[-0.09, 0], [-0.055, 0], [-0.055, 0.055], [0.055, 0.055], [0.055, 0], [0.09, 0], [0.09, 0.09], [-0.09, 0.09]], [x, y - 0.025, 0.3], [1, 0, 0], [0, 0, 1], [0, 0.05, 0], "m-d", "handle");
      const f = onY(g, x - 0.23, y + 0.085, 0.3);
      L2(f, 0.0, 0.07, 0.46, 0.07, "line"); R2(f, 0.07, 0.04, 0.06, 0.06, "ink", 0.01); R2(f, 0.33, 0.04, 0.06, 0.06, "ink", 0.01);
      const t = onTop(g, x - 0.23, y - 0.085, 0.3); L2(t, 0.0, 0.085, 0.46, 0.085, "line thin");
    },
    vehicle_listing(g, x, y) { // a car seen from its side: body, big windows, wheels with hubs
      const wheel = (u, yy) => { const c = cyl(g, [x + u, yy, 0.07], [0, 0.05, 0], 0.07, "m-d", "wheel", 20); const h = decal(g, add(c.cap.c, [0, 0.001, 0]), [1, 0, 0], [0, 0, 1]); C2(h, 0, 0, 0.03, "hub"); };
      wheel(-0.17, y - 0.18); wheel(0.17, y - 0.18);
      prism(g, [[-0.31, 0.05], [0.31, 0.05], [0.32, 0.13], [0.28, 0.18], [0.12, 0.2], [0.04, 0.32], [-0.17, 0.32], [-0.25, 0.2], [-0.32, 0.18], [-0.32, 0.08]], [x, y - 0.15, 0], [1, 0, 0], [0, 0, 1], [0, 0.3, 0], "m-w", "carbody");
      const s = decal(g, [x, y + 0.15, 0], [1, 0, 0], [0, 0, 1]);
      D2(s, pathOf([[0.02, 0.3], [0.09, 0.205], [-0.05, 0.205], [-0.05, 0.3]]), "glass"); D2(s, pathOf([[-0.08, 0.3], [-0.08, 0.205], [-0.215, 0.205], [-0.16, 0.3]]), "glass");
      L2(s, -0.04, 0.13, 0.02, 0.13, "line thin");
      wheel(-0.17, y + 0.13); wheel(0.17, y + 0.13);
    },
    hotel_or_travel(g, x, y) { // a hotel: a tall building with rows of windows, an entrance with a canopy, an H sign on the roof
      const Hh = 0.6;
      blk(g, x - 0.17, y - 0.15, 0, 0.34, 0.3, Hh);
      const fy = onY(g, x - 0.17, y + 0.15, Hh);
      for (let r = 0; r < 4; r++) for (let c = 0; c < 3; c++) R2(fy, 0.04 + c * 0.1, 0.05 + r * 0.1, 0.06, 0.06, "glass");
      R2(fy, 0.12, Hh - 0.13, 0.1, 0.13, "ink", 0.01);
      const fx = onX(g, x + 0.17, y + 0.15, Hh);
      for (let r = 0; r < 4; r++) for (let c = 0; c < 3; c++) R2(fx, 0.035 + c * 0.09, 0.05 + r * 0.1, 0.05, 0.06, "glass");
      prism(g, [[0, 0.17], [0.09, 0.15], [0.09, 0.13], [0, 0.15]], [x - 0.08, y + 0.15, 0], [0, 1, 0], [0, 0, 1], [0.16, 0, 0], "m-i", "canopy");
      blk(g, x - 0.04, y + 0.06, 0.04, 0.03, 0.09, 0.05, "m-d", "post"); blk(g, x - 0.15, y - 0.02, Hh, 0.3, 0.05, 0.26, "m-i", "sign");
      const sg = onY(g, x - 0.15, y + 0.03, Hh + 0.26);
      const t = el("text", { class: "glyph sign", x: 0.15, y: 0.215, "font-size": 0.24, "text-anchor": "middle" }, sg); t.textContent = "H";
    },
    local_business(g, x, y) { // a shop: a deep striped awning over the window and the door, a sign band
      blk(g, x - 0.2, y - 0.15, 0, 0.4, 0.3, 0.4);
      const f = onY(g, x - 0.2, y + 0.15, 0.4); R2(f, 0.03, 0.03, 0.34, 0.06, "ink", 0.01); R2(f, 0.04, 0.21, 0.2, 0.15, "glass"); R2(f, 0.27, 0.18, 0.09, 0.22, "ink", 0.01);
      prism(g, [[0, 0.32], [0.2, 0.21], [0.2, 0.16], [0, 0.27]], [x - 0.22, y + 0.15, 0], [0, 1, 0], [0, 0, 1], [0.44, 0, 0], "m-w", "awning");
      const len = Math.hypot(0.2, 0.11);
      const st = decal(g, [x - 0.22, y + 0.15, 0.32], [1, 0, 0], unit([0, 0.2, -0.11]));
      for (let k = 0; k < 8; k++) if (k % 2 === 0) R2(st, k * 0.055, 0, 0.055, len, "stripe");
      const fr = decal(g, [x - 0.22, y + 0.35, 0.21], [1, 0, 0], [0, 0, -1]);
      for (let k = 0; k < 8; k++) if (k % 2 === 0) R2(fr, k * 0.055, 0, 0.055, 0.05, "stripe");
    },
    reviews(g, x, y) { // a speech bubble with a star
      prism(g, bubble(-0.21, 0.15, 0.21, 0.48, 0.1, [-0.12, -0.02, -0.19, 0.0]), [x, y - 0.035, 0], [1, 0, 0], [0, 0, 1], [0, 0.07, 0], "m-w");
      const f = decal(g, [x, y + 0.035, 0], [1, 0, 0], [0, 0, 1]); D2(f, pathOf(star(0, 0.31, 0.13, 0.055)), "ink");
    },
    event(g, x, y) { // a desk calendar: two rings, a dark band and a big date
      blk(g, x - 0.2, y - 0.07, 0, 0.4, 0.14, 0.44);
      const f = onY(g, x - 0.2, y + 0.07, 0.44);
      R2(f, 0, 0, 0.4, 0.12, "ink");
      const t = el("text", { class: "glyph num", x: 0.2, y: 0.375, "font-size": 0.23, "text-anchor": "middle" }, f); t.textContent = "17";
      [0.1, 0.3].forEach((u) => line3(g, arc3([x - 0.2 + u, y + 0.035, 0.44], 0.03, 0.075, [1, 0, 0], Math.PI, 0, 10), "hdl ring"));
    },
    discussion(g, x, y) { // two speech bubbles, one answering the other
      prism(g, bubble(-0.26, 0.24, 0.08, 0.5, 0.07, [-0.19, -0.11, -0.24, 0.12]), [x, y - 0.09, 0], [1, 0, 0], [0, 0, 1], [0, 0.06, 0], "m-w");
      const b = decal(g, [x, y - 0.03, 0], [1, 0, 0], [0, 0, 1]); L2(b, -0.21, 0.42, 0.03, 0.42, "line"); L2(b, -0.21, 0.34, -0.03, 0.34, "line");
      prism(g, bubble(-0.06, 0.07, 0.26, 0.33, 0.07, [0.1, 0.18, 0.25, -0.04]), [x, y + 0.02, 0], [1, 0, 0], [0, 0, 1], [0, 0.06, 0], "m-w");
      const f = decal(g, [x, y + 0.08, 0], [1, 0, 0], [0, 0, 1]); [0.03, 0.1, 0.17].forEach((u) => C2(f, u, 0.2, 0.027, "ink"));
    },
  };
  function pageShape(g, x, y) { // any other page type: a standing page with a folded corner
    prism(g, [[-0.17, 0], [0.17, 0], [0.17, 0.36], [0.08, 0.45], [-0.17, 0.45]], [x, y - 0.02, 0], [1, 0, 0], [0, 0, 1], [0, 0.04, 0], "m-w");
    const f = decal(g, [x, y + 0.02, 0], [1, 0, 0], [0, 0, 1]); [0.32, 0.25, 0.18, 0.11].forEach((v) => L2(f, -0.12, v, 0.12, v, "line thin"));
  }

  /* the floor plan, in tiles: the request path along x, the parser behind, the learning loop in front */
  const O = {
    url: { x: 0, y: -0.3, title: "URL in", sub: "waiting", lab: [24, 170] },
    fetch: { x: 2.0, y: -0.55, title: "Fetch", sub: "live fetch", lab: [252, 26] },
    router: { x: 4.0, y: -0.6, title: "Router", sub: "page type?", lab: [414, 40] },
    pick: { x: 9.0, y: -0.6, title: "Options + pick", sub: "", lab: [566, 196] },
    result: { x: 10.75, y: -0.5, title: "Result", sub: "–", lab: [700, 392] },
    parser: { x: 10.3, y: -4.4, title: "Parser", sub: "not written yet", lab: [740, 146] },
    checks: { x: 13.6, y: -4.4, title: "Checks", sub: "", lab: [860, 186] },
    stack: { x: 10.5, y: 2.5, title: "Sample stack", sub: "0 of 10", lab: [270, 486] },
    writer: { x: 13.4, y: 2.3, title: "Parser writer", sub: "Local model", lab: [706, 562] }
  };
  const RACK_X = 6.05, RACK_DX = 1.05;
  const KLOOP = { x: 10.32, y: -3.05 };
  const api = { onNodeClick: null, speed: 1, nodes: {}, edges: {}, view: null, models: [] };
  let svg, gFloor, gRails, gObj, gLabels, gTok;
  const tokens = new Map();
  let raf = 0;

  function node(id, aria) {
    const g = el("g", { class: "obj", "data-id": id, tabindex: "0", role: "button", "aria-label": aria }, gObj);
    g.addEventListener("click", () => api.onNodeClick && api.onNodeClick(id));
    g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); api.onNodeClick && api.onNodeClick(id); } });
    return g;
  }
  function label(id, at, title, sub) {
    const o = O[id];
    const g = el("g", { class: "lbl", "data-for": id, "data-tip": id }, gLabels);
    const ax = at[0], ay = at[1];
    const lx = o.lab[0], ly = o.lab[1];
    const tx = Math.max(lx, Math.min(lx + 60, ax)), ty = ay < ly ? ly - 16 : ly + 24;
    el("line", { class: "leader", x1: ax.toFixed(1), y1: ay.toFixed(1), x2: tx.toFixed(1), y2: ty.toFixed(1) }, g);
    const t = el("text", { class: "lt", x: lx, y: ly }, g); t.textContent = title;
    const s = el("text", { class: "ls", x: lx, y: ly + 17 }, g); s.textContent = sub || "";
    return { g, t, s };
  }
  function frame(g, n) {
    try {
      const old = g.querySelector(":scope > .focusbox"); if (old) old.remove();
      const b = g.getBBox();
      n.focus = el("rect", { class: "focusbox", x: b.x - 8, y: b.y - 8, width: b.width + 16, height: b.height + 16, rx: 8 }, g);
      g.insertBefore(n.focus, g.firstChild);
    } catch (_) { /* not rendered yet */ }
  }
  const rackX = (i) => RACK_X + (i % 2) * RACK_DX;

  /* ---------- the objects ---------- */
  function drawUrl(g, o, nd) { // three browser windows, one behind the other: a tab, an address bar, a page
    const w = 1.2;
    const wins = [{ X: o.x + 0.04, y0: o.y - 0.42, h: 0.68 }, { X: o.x + 0.28, y0: o.y - 0.12, h: 0.62 }, { X: o.x + 0.52, y0: o.y + 0.18, h: 0.56 }];
    wins.forEach((v, k) => {
      prism(g, [[0.05, 0], [0.42, 0], [0.38, 0.09], [0.09, 0.09]], [v.X, v.y0 + w, v.h], [0, -1, 0], [0, 0, 1], [-0.05, 0, 0], "m-w", "tab");
      blk(g, v.X - 0.05, v.y0, 0, 0.05, w, v.h, "m-w", "win");
      const f = onX(g, v.X, v.y0 + w, v.h);
      R2(f, 0, 0, w, 0.15, "soft");
      [0.06, 0.12, 0.18].forEach((u) => C2(f, u, 0.075, 0.02, "ink"));
      R2(f, 0.26, 0.03, w - 0.32, 0.09, "paper", 0.045); R2(f, 0.31, 0.058, 0.026, 0.034, "ink"); L2(f, 0.37, 0.075, 0.82, 0.075, "line thin");
      if (k === 2) {
        R2(f, 0.07, 0.22, 0.36, 0.25, "glass"); D2(f, "M0.09,0.45 L0.18,0.34 L0.25,0.4 L0.31,0.32 L0.41,0.45 Z", "ink soft2");
        [0.26, 0.33, 0.4].forEach((v2) => L2(f, 0.5, v2, w - 0.1, v2, "line"));
        L2(f, 0.07, 0.51, w - 0.1, 0.51, "line");
      }
    });
    nd.anchor = P(o.x + 0.5, o.y + 1.3, 0.2);
  }
  function drawFetch(g, o, nd) { // the web (a globe) sends a page down into a tray
    const tx = o.x + 0.02, ty = o.y + 0.1, tw = 0.98;
    tray(g, tx, ty, tw, tw, 0.2, 0.11, 0.06, (inner) => {
      const pg = blk(inner, tx + 0.22, ty + 0.24, 0.03, 0.5, 0.48, 0.02, "m-w", "page");
      const l = onTop(inner, tx + 0.22, ty + 0.24, 0.05); [0.1, 0.18, 0.26, 0.34].forEach((v) => L2(l, 0.08, v, 0.42, v, "line thin"));
      void pg;
      prism(inner, [[0, 0], [0.13, 0.17], [0.05, 0.17], [0.05, 0.44], [-0.05, 0.44], [-0.05, 0.17], [-0.13, 0.17]], [tx + tw / 2 + 0.05, ty + tw / 2 - 0.03, 0.14], [1, 0, 0], [0, 0, 1], [0, 0.06, 0], "m-i", "arrow");
    });
    sphere(g, [tx + tw / 2 - 0.1, ty + tw / 2 - 0.12, 1.08], 0.3, "globe");
    nd.anchor = P(tx + tw / 2 - 0.1, ty + tw / 2 - 0.12, 1.38);
  }
  function drawRouter(g, o, nd) { // a network router: antennas, a row of lights, ports toward the models
    const x = o.x, y = o.y, L = 1.25, D = 1.0, Hh = 0.28;
    [0.18, 0.5, 0.82].forEach((f, k) => cyl(g, [x + 0.14, y + D * f, Hh - 0.02], [-0.06, (k - 1) * 0.1, 0.62], 0.035, "m-d", "antenna", 14));
    blk(g, x, y, 0, L, D, Hh, "m-w", "body");
    const fy = onY(g, x, y + D, Hh);
    L2(fy, 0.08, 0.07, L - 0.08, 0.07, "line thin");
    nd.leds = [];
    for (let k = 0; k < 6; k++) nd.leds.push(C2(fy, 0.18 + k * 0.17, 0.165, 0.032, "led"));
    const fx = onX(g, x + L, y + D, Hh);
    for (let k = 0; k < 4; k++) R2(fx, 0.12 + k * 0.21, 0.08, 0.15, 0.12, "port", 0.01);
    const tp = onTop(g, x, y, Hh); for (let k = 0; k < 5; k++) L2(tp, 0.5 + k * 0.1, 0.25, 0.5 + k * 0.1, 0.75, "line thin");
    nd.anchor = P(x + 0.14, y + 0.5, 0.95);
  }
  function drawPick(g, o, nd) { // a tray of option cards: one lifted and checked
    const x = o.x, y = o.y, w = 1.2;
    nd.cards = [];
    tray(g, x, y, w, w, 0.18, 0.1, 0.06, (inner) => {
      [{ X: x + 0.34, z: 0.04 }, { X: x + 0.64, z: 0.4 }, { X: x + 0.94, z: 0.04 }].forEach((c, k) => {
        const cg = el("g", { class: "optcard" + (k === 1 ? " picked" : "") }, inner);
        blk(cg, c.X - 0.03, y + 0.16, c.z, 0.03, 0.88, 0.56, "m-w");
        const f = onX(cg, c.X, y + 1.04, c.z + 0.56);
        L2(f, 0.08, 0.12, 0.5, 0.12, "line"); L2(f, 0.08, 0.21, 0.66, 0.21, "line thin"); L2(f, 0.08, 0.29, 0.58, 0.29, "line thin");
        if (k === 1) { C2(f, 0.72, 0.17, 0.115, "mark"); D2(f, "M0.665,0.17 L0.71,0.22 L0.785,0.12", "tick"); }
        nd.cards.push(cg);
      });
    });
    nd.anchor = P(x + 0.64, y + 0.6, 0.96);
  }
  function drawResult(g, o, nd) { // a data card with { } and field rows, on a small stand
    const x = o.x, y = o.y;
    blk(g, x + 0.12, y + 0.42, 0, 0.78, 0.34, 0.1, "m-w", "stand");
    blk(g, x, y + 0.55, 0.1, 1.02, 0.05, 0.8, "m-w", "card");
    const f = onY(g, x, y + 0.6, 0.9);
    T2(f, 0.04, 0.58, "{", 0.5, "glyph brace"); T2(f, 0.76, 0.58, "}", 0.5, "glyph brace");
    [[0.18, 0.16, 0.32], [0.3, 0.12, 0.38], [0.42, 0.18, 0.26], [0.54, 0.1, 0.34]].forEach(([v, kw, vw]) => { R2(f, 0.24, v - 0.035, kw, 0.07, "ink", 0.012); R2(f, 0.24 + kw + 0.05, v - 0.035, vw, 0.07, "glass", 0.012); });
    nd.anchor = P(x + 0.5, y + 0.6, 0.9);
  }
  function drawParser(g, o, nd) { // a conveyor press: pages go in, the stamping head carries the lightning mark
    const x = o.x, y = o.y, L = 1.7;
    blk(g, x + 0.66, y - 0.24, 0, 0.3, 0.22, 1.24, "m-w", "column");
    cyl(g, [x + 0.08, y + 0.04, 0.13], [0, 0.62, 0], 0.11, "m-d", "roller", 20);
    blk(g, x + 0.08, y + 0.04, 0, L - 0.16, 0.62, 0.22, "m-w", "frame");
    blk(g, x + 0.08, y + 0.08, 0.22, L - 0.16, 0.54, 0.02, "m-d", "belt");
    const belt = onTop(g, x + 0.08, y + 0.08, 0.24); for (let k = 1; k < 10; k++) L2(belt, k * 0.154, 0.02, k * 0.154, 0.52, "rib");
    cyl(g, [x + L - 0.08, y + 0.04, 0.13], [0, 0.62, 0], 0.11, "m-d", "roller", 20);
    blk(g, x + 0.18, y + 0.15, 0.24, 0.34, 0.4, 0.02, "m-w", "sheet");
    blk(g, x + 1.18, y + 0.15, 0.24, 0.34, 0.4, 0.02, "m-w", "sheet");
    const done = onTop(g, x + 1.18, y + 0.15, 0.26); D2(done, "M0.1,0.2 L0.15,0.26 L0.25,0.13", "tick dark");
    blk(g, x + 0.62, y + 0.14, 0.3, 0.4, 0.4, 0.1, "m-d", "stamp");
    blk(g, x + 0.58, y + 0.1, 0.4, 0.48, 0.48, 0.5, "m-w", "head");
    const hf = onY(g, x + 0.58, y + 0.58, 0.9);
    nd.bolt = D2(hf, "M0.27,0.06 L0.12,0.27 L0.24,0.27 L0.18,0.45 L0.37,0.2 L0.25,0.2 L0.3,0.06 Z", "boltmark");
    blk(g, x + 0.62, y - 0.24, 0.9, 0.38, 0.86, 0.22, "m-w", "arm");
    nd.anchor = P(x + 0.82, y + 0.34, 1.12);
    nd.marks = el("g", { class: "pmarks" }, gLabels);
  }
  function drawChecks(g, o, nd) { // an inspection gate: posts, a scanning plane, a beam with check lamps
    const x = o.x, y = o.y;
    blk(g, x, y, 0, 0.26, 0.26, 1.25, "m-w", "post");
    face(g, [[x + 0.13, y + 0.26, 0], [x + 0.13, y + 1.5, 0], [x + 0.13, y + 1.5, 1.25], [x + 0.13, y + 0.26, 1.25]], [1, 0, 0], "m-g", "scan");
    blk(g, x, y + 1.5, 0, 0.26, 0.26, 1.25, "m-w", "post");
    blk(g, x - 0.02, y - 0.06, 1.25, 0.32, 1.88, 0.32, "m-w", "beam");
    const f = onX(g, x + 0.3, y + 1.82, 1.57);
    nd.lamps = {};
    ["samples", "shots", "backend", "laya2"].forEach((k, i) => {
      const lg = el("g", { class: "lamp" }, f);
      const u = 1.54 - i * 0.42, v = 0.16;
      C2(lg, u, v, 0.125, "ld");
      D2(lg, `M${u - 0.05},${v} L${u - 0.012},${v + 0.045} L${u + 0.055},${v - 0.045}`, "lg lg-ok");
      D2(lg, `M${u - 0.04},${v - 0.04} L${u + 0.04},${v + 0.04} M${u + 0.04},${v - 0.04} L${u - 0.04},${v + 0.04}`, "lg lg-bad");
      nd.lamps[k] = lg;
    });
    prism(g, [[0, 0.2], [0.09, 0.29], [0.2, 0.18], [0.46, 0.44], [0.55, 0.35], [0.2, 0.0]], [x + 0.17, y + 1.15, 1.57], [0, -1, 0], [0, 0, 1], [-0.07, 0, 0], "m-i", "checksign");
    nd.anchor = P(x + 0.15, y + 0.9, 2.02);
  }
  function drawStack(g, o, nd) { // a letter tray: a back wall, sloped sides, a low front lip; it fills with sheets
    const x = o.x, y = o.y, w = 1.15, d = 1.15, t = 0.06, hb = 0.6, hf = 0.13;
    const far = el("g", { class: "tray-far" }, g);
    blk(far, x, y, 0, w, t, hb);
    prism(far, [[0, 0], [d, 0], [d, hf], [0, hb]], [x, y, 0], [0, 1, 0], [0, 0, 1], [t, 0, 0], "m-w", "side");
    blk(far, x + t, y + t, 0, w - 2 * t, d - 2 * t, 0.03);
    nd.sheets = el("g", { class: "tray-in" }, g);
    const near = el("g", { class: "tray-near" }, g);
    prism(near, [[0, 0], [d, 0], [d, hf], [0, hb]], [x + w - t, y, 0], [0, 1, 0], [0, 0, 1], [t, 0, 0], "m-w", "side");
    blk(near, x, y + d - t, 0, w, t, hf);
    const lip = onY(near, x, y + d, hf); R2(lip, w / 2 - 0.14, 0.035, 0.28, 0.06, "soft", 0.01);
    nd.trayGeom = { x, y, w };
    nd.anchor = P(x + 0.4, y + 0.4, 0.6);
  }
  function drawWriter(g, o, nd) { // a typewriter: keys on a slope, a roller, a sheet with code coming out
    const x = o.x, y = o.y, Wd = 1.1;
    prism(g, [[0, 0], [1.0, 0], [1.0, 0.1], [0.94, 0.14], [0.5, 0.36], [0.1, 0.42], [0, 0.42]], [x, y, 0], [0, 1, 0], [0, 0, 1], [Wd, 0, 0], "m-w", "body");
    const sl = Math.hypot(0.44, 0.22);
    const k = decal(g, [x, y + 0.5, 0.36], [1, 0, 0], unit([0, 0.44, -0.22]));
    for (let r = 0; r < 3; r++) for (let c = 0; c < 8; c++) C2(k, 0.14 + c * 0.117 + (r % 2) * 0.05, 0.1 + r * 0.12, 0.036, "key");
    R2(k, 0.34, sl - 0.11, 0.42, 0.06, "key", 0.03);
    nd.card = el("g", { class: "card" }, g);
    blk(nd.card, x + 0.22, y + 0.14, 0.44, 0.66, 0.02, 0.62, "m-w", "paper");
    const p = onY(nd.card, x + 0.22, y + 0.16, 1.06);
    T2(p, 0.06, 0.2, "</>", 0.17, "glyph code");
    [[0.3, 0.42], [0.38, 0.5], [0.46, 0.34], [0.54, 0.46]].forEach(([v, len], i) => L2(p, 0.06 + (i % 2) * 0.06, v, 0.06 + (i % 2) * 0.06 + len, v, "line"));
    cyl(g, [x - 0.07, y + 0.22, 0.5], [Wd + 0.14, 0, 0], 0.085, "m-d", "platen", 20);
    cyl(g, [x - 0.13, y + 0.22, 0.5], [0.06, 0, 0], 0.06, "m-d", "knob", 16);
    cyl(g, [x + Wd + 0.07, y + 0.22, 0.5], [0.06, 0, 0], 0.06, "m-d", "knob", 16);
    nd.anchor = P(x + 0.55, y + 0.15, 1.06);
  }
  function drawMagnifier(g) { // the Laya re-check: a magnifier inside a loop arrow
    const x = KLOOP.x, y = KLOOP.y, cz = 0.48;
    const fl = onTop(g, x - 0.5, y - 0.5, 0);
    D2(fl, "M0.5,0.08 A0.42,0.42 0 1 1 0.1,0.36", "loop");
    D2(fl, "M0.02,0.39 L0.115,0.3 L0.16,0.43 Z", "loophead");
    cyl(g, [x + 0.1, y - 0.01, cz - 0.16], [0.17, 0, -0.26], 0.04, "m-d", "mhandle", 14);
    const ring = cyl(g, [x, y - 0.03, cz], [0, 0.06, 0], 0.2, "m-d", "mring", 32);
    const lens = decal(g, add(ring.cap.c, [0, 0.001, 0]), [1, 0, 0], [0, 0, -1]);
    C2(lens, 0, 0, 0.155, "lens"); D2(lens, "M-0.09,-0.04 A0.1,0.1 0 0 1 -0.02,-0.1", "shine");
    return P(x, y, cz + 0.24);
  }
  function drawModel(g, m, x, y) {
    (MODEL_SHAPES[m.id] || pageShape)(g, x, y);
  }

  api.build = function (root, models) {
    root.innerHTML = "";
    svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "iso", role: "group", "aria-label": "The pipeline as a scene: browser windows, a globe sending a page into a tray, a network router, eleven page-type models (a shopping bag, a house, a clipboard list, a newspaper, a briefcase, a car, a hotel, a shop, a speech bubble with a star, a calendar, two speech bubbles), a tray of option cards, a data card, a conveyor press, an inspection gate, a paper tray, a typewriter and a magnifier", xmlns: NS }, root);
    svgDefs = el("defs", null, svg);
    const pat = el("pattern", { id: "v3-dots", width: (C30 * U / 2).toFixed(2), height: (S30 * U / 2).toFixed(2), patternUnits: "userSpaceOnUse" }, svgDefs);
    el("circle", { class: "dot", cx: 1, cy: 1, r: 1 }, pat);
    gFloor = el("g", { class: "floor" }, svg);
    gRails = el("g", { class: "rails" }, svg);
    gObj = el("g", { class: "objs" }, svg);
    gLabels = el("g", { class: "labels" }, svg);
    gTok = el("g", { class: "toks", "pointer-events": "none" }, svg);
    api.nodes = {}; api.edges = {};
    api.models = (models || []).filter((m) => m.kind !== "router");
    el("rect", { class: "platedots", x: -40, y: -20, width: W + 80, height: H + 40, fill: "url(#v3-dots)" }, gFloor);
    const n = api.models.length;
    const rackY = (i) => -2.6 + i * (5.2 / Math.max(1, n - 1));
    const R = (id, list, cls) => { const p = el("path", { class: "rail " + (cls || ""), d: railPath(list) }, gRails); api.edges[id] = { p }; return p; };
    R("url-fetch", [[0.6, 0], [2.1, 0]]);
    R("fetch-router", [[3.0, 0], [4.2, 0]]);
    api.models.forEach((m, i) => { const y = rackY(i), x = rackX(i); R("in:" + m.id, [[5.25, 0], [5.6, 0], [x, y]], "fan"); R("out:" + m.id, [[x + 0.5, y], [8.45, 0], [9.1, 0]], "fan"); });
    R("pick-result", [[10.1, 0], [10.9, 0]]);
    R("router-parser", [[4.7, -0.7], [4.7, -4.05], [10.4, -4.05]], "fast");
    R("parser-result", [[11.2, -3.66], [11.2, -0.45]]);
    R("parser-pick", [[10.5, -3.66], [9.62, -0.62]], "kloop");
    R("result-stack", [[11.1, 0.6], [11.1, 2.5]], "loop");
    R("stack-writer", [[11.65, 3.0], [13.4, 3.0]], "loop");
    R("writer-checks", [[14.1, 2.3], [14.1, -2.9]], "loop");
    R("checks-parser", [[13.6, -4.05], [12.0, -4.05]], "loop");

    const DRAW = { url: drawUrl, fetch: drawFetch, router: drawRouter, pick: drawPick, result: drawResult, parser: drawParser, checks: drawChecks, stack: drawStack, writer: drawWriter };
    const order = ["checks", "parser", "url", "fetch", "router", "rack", "kloop", "pick", "result", "stack", "writer"];
    order.forEach((id) => {
      if (id === "rack") {
        // back row first, then the front row, each from the far end of the row to the near end
        const idx = api.models.map((m, i) => i).sort((a, b) => (a % 2) - (b % 2) || a - b);
        idx.forEach((i) => {
          const m = api.models[i], y = rackY(i), x = rackX(i) + 0.25;
          const g = node("m:" + m.id, `Laya model: ${m.name}`);
          g.classList.add("mdl");
          const nd = { id: "m:" + m.id, g, y, x, model: m };
          el("ellipse", { class: "mshadow", cx: P(x, y, 0)[0].toFixed(1), cy: P(x, y, 0)[1].toFixed(1), rx: 21, ry: 11 }, g);
          nd.body = el("g", { class: "mbody" }, g);
          drawModel(nd.body, m, x, y);  // its name shows in the page's tooltip (no SVG <title>: that would be a second one)
          api.nodes[nd.id] = nd;
        });
        return;
      }
      if (id === "kloop") { api.kloopAt = null; return; }
      const o = O[id];
      const g = node(id, o.title);
      const nd = { id, g, o };
      DRAW[id](g, o, nd);
      api.nodes[id] = nd;
    });
    // labels (2D), leader lines to each object
    Object.keys(O).forEach((id) => { const nd = api.nodes[id]; const L = label(id, nd.anchor, O[id].title, O[id].sub); nd.lt = L.t; nd.ls = L.s; nd.lg = L.g; });
    api.rackLabel = label("router", P(RACK_X + 0.2, 2.9, 0.42), "", "");
    api.rackLabel.g.classList.add("racklbl");
    api.rackLabel.g.setAttribute("data-tip", "models"); api.rackLabel.g.setAttribute("tabindex", "0"); api.rackLabel.g.setAttribute("role", "img"); api.rackLabel.g.setAttribute("aria-label", "Laya models");
    api.rackLabel.g.querySelector(".leader").setAttribute("x2", api.rackLabel.g.querySelector(".leader").getAttribute("x1"));
    api.rackLabel.t.setAttribute("x", "108"); api.rackLabel.t.setAttribute("y", "386");
    api.rackLabel.s.setAttribute("x", "108"); api.rackLabel.s.setAttribute("y", "403");
    api.rackLabel.t.textContent = "Laya models"; api.rackLabel.s.textContent = `${api.models.length} page types`;
    api.rackKey = el("polygon", { class: "rackkey gone", points: pts([[96, 381], [102, 377.5], [108, 381], [102, 384.5]].map(([x, y]) => [x - 6, y - 4])) }, api.rackLabel.g);
    // markup note, manual chip, the K re-check (a magnifier on a loop, with its K badge), the writer's spinner
    const fa = api.nodes.fetch.anchor;
    void fa; api.markup = el("text", { class: "note gone", x: O.fetch.lab[0], y: O.fetch.lab[1] + 34, "data-tip": "markup", tabindex: "0", role: "img", "aria-label": "+ page markup" }, gLabels); api.markup.textContent = "+ page markup";
    api.kbadge = el("g", { class: "obj kdial", "data-id": "kloop", tabindex: "0", role: "button", "aria-label": "Laya re-check: K and the next check" }, gLabels);
    const top = drawMagnifier(el("g", { class: "kmag" }, api.kbadge));
    api.kchip = el("g", { transform: `translate(${(top[0] - 140).toFixed(1)},${(top[1] - 6).toFixed(1)})` }, api.kbadge);
    api.kbg = el("rect", { class: "kb", x: 0, y: 0, width: 124, height: 36, rx: 8 }, api.kchip);
    api.ktxt = el("text", { class: "kt", x: 12, y: 16 }, api.kchip); api.ktxt.textContent = "K 25";
    api.ktxt2 = el("text", { class: "kt2", x: 12, y: 30 }, api.kchip);
    api.kbadge.addEventListener("click", () => api.onNodeClick && api.onNodeClick("kloop"));
    api.kbadge.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); api.onNodeClick && api.onNodeClick("kloop"); } });
    const ra = api.nodes.router.o;
    api.manual = el("g", { class: "manual gone", "data-tip": "manual", tabindex: "0", role: "img", "aria-label": "Page type: you pick" }, gLabels);
    const mp = P(ra.x + 0.6, ra.y + 0.7, 1.05);
    el("rect", { class: "manualbox", x: (mp[0] - 56).toFixed(1), y: (mp[1] - 34).toFixed(1), width: 112, height: 26, rx: 13 }, api.manual);
    api.manualTxt = el("text", { class: "manualtxt", x: mp[0].toFixed(1), y: (mp[1] - 16).toFixed(1), "text-anchor": "middle" }, api.manual);
    Object.values(api.nodes).forEach((nd) => frame(nd.g, nd));
    api.kframe = {}; frame(api.kbadge, api.kframe);
    api.view = null;
    layout({ router: true, models: {}, manualType: null, markup: false, shots: true, double: { enabled: false }, nLearn: 10, k: 25, provider: "Local model", providerModel: "" });
    setStack(0, 10, null);
  };

  function layout(view) {
    api.view = view;
    const N = api.nodes, E = api.edges;
    const routerOn = !!view.router;
    N.router.g.classList.toggle("off", !routerOn);
    api.manual.classList.toggle("gone", routerOn);
    if (!routerOn) { api.manualTxt.textContent = "you pick: " + clip(view.manualLabel || "type", 12); api.manual.setAttribute("aria-label", "Page type: you pick " + (view.manualLabel || "a type")); }
    api.models.forEach((m) => {
      const nd = N["m:" + m.id];
      const on = view.models[m.id] !== false;
      let dim = !on;
      if (!routerOn) dim = dim || (view.manualType && view.manualType !== m.id);
      nd.g.classList.toggle("off", !on);
      nd.g.setAttribute("aria-label", `Laya model: ${m.name}${on ? "" : " (off)"}`);
      E["in:" + m.id].p.classList.toggle("off", dim); E["out:" + m.id].p.classList.toggle("off", dim);
    });
    if (routerOn && api.wasManual) setScores(null, null);
    api.wasManual = !routerOn;
    if (!routerOn) {
      api.models.forEach((m) => { const me = m.id === view.manualType; N["m:" + m.id].g.classList.toggle("win", me); E["in:" + m.id].p.classList.toggle("win", me); E["out:" + m.id].p.classList.toggle("win", me); });
      const mm = api.models.find((m) => m.id === view.manualType);
      api.rackLabel.t.textContent = mm ? "You picked: " + mm.name : "Laya models"; api.rackLabel.s.textContent = "the router is off";
      placeRackLabel(mm ? api.nodes["m:" + mm.id] : null);
    }
    const dm = view.double && view.double.enabled ? view.double.method : null;
    const vis = { samples: true, shots: !!view.shots, backend: dm === "backend" || dm === "both", laya2: dm === "laya" || dm === "both" };
    Object.keys(N.checks.lamps).forEach((k) => N.checks.lamps[k].classList.toggle("gone", !vis[k]));
    if (!api.checksSet) N.checks.ls.textContent = Object.keys(vis).filter((k) => vis[k]).length + " checks on";
    api.markup.classList.toggle("gone", !view.markup);
    N.writer.ls.textContent = clip(view.provider || "–", 22) + (view.providerModel ? " · " + clip(view.providerModel, 18) : "");
    if (!api.kSet) api.setKLabel(`K ${view.k || "?"} · no parser yet`);
    if (api.stackSite == null) setStack(0, view.nLearn || 10, null);
    else setStack(api.stackN || 0, api.stackNN || view.nLearn || 10, api.stackSiteObj);
  }
  api.apply = function (view) { layout(view); };

  function setSub(id, s) {
    const nd = api.nodes[id]; if (!nd || !nd.ls) return;
    nd.ls.textContent = s;
  }
  function flash(id) { const nd = api.nodes[id]; if (!nd) return; nd.g.classList.remove("flash"); void nd.g.getBBox(); nd.g.classList.add("flash"); }
  function setState(id, cls, on) { const nd = api.nodes[id]; if (nd) nd.g.classList.toggle(cls, on); }
  function setStack(n, N, site) {
    const nd = api.nodes.stack, tg = nd.trayGeom;
    api.stackN = n;
    nd.sheets.innerHTML = "";
    const cap = Math.min(N, 10), filled = N > 10 ? Math.round(Math.min(n, N) / N * 10) : Math.min(n, N);
    const jit = [[0.01, -0.02], [-0.02, 0.01], [0.02, 0.02], [-0.01, -0.01], [0.015, -0.015], [-0.02, 0.02], [0.02, 0], [0, -0.02], [-0.015, 0.015], [0.01, 0.01]];
    for (let i = 0; i < filled; i++) {
      const j = jit[i % jit.length];
      blk(nd.sheets, tg.x + 0.13 + j[0], tg.y + 0.13 + j[1], 0.05 + i * 0.052, 0.86, 0.86, 0.03, "m-w", "sheet" + (i === filled - 1 ? " lastsheet" : ""));
      if (i === filled - 1) { const l = onTop(nd.sheets, tg.x + 0.13 + j[0], tg.y + 0.13 + j[1], 0.08 + i * 0.052); L2(l, 0.1, 0.12, 0.5, 0.12, "line"); [0.24, 0.34, 0.44, 0.54, 0.64].forEach((v) => L2(l, 0.1, v, 0.74, v, "line thin")); }
    }
    const ghosts = el("g", { class: "ghosts" }, nd.sheets);
    for (let i = filled; i < cap; i++) blk(ghosts, tg.x + 0.13, tg.y + 0.13, 0.05 + i * 0.052, 0.86, 0.86, 0.03, "m-w", "sheet ghost");
    void cap;
    const more = Math.max(0, n - N);
    nd.ls.textContent = site ? `${clip(site.host, 18)} · ${more ? N + " of " + N + " + " + more : n + " of " + N}` : `${n} of ${N} · the writer starts at ${N}`;
  }
  api.setStack = function (site, n, N) { api.stackSite = site ? site.key : null; api.stackSiteObj = site || null; api.stackNN = site ? N : null; setStack(n, N, site); };
  function setScores(scores, win) {
    api.lastWin = win;
    api.models.forEach((m) => {
      const nd = api.nodes["m:" + m.id];
      const sc = scores && scores[m.id] != null ? Math.max(0, Math.min(1, +scores[m.id])) : 0;
      nd.body.style.transform = scores ? `translateY(${(-4 - 16 * sc).toFixed(1)}px)` : "";
      nd.g.classList.toggle("win", m.id === win);
      api.edges["in:" + m.id].p.classList.toggle("win", m.id === win);
      api.edges["out:" + m.id].p.classList.toggle("win", m.id === win);
    });
    const m = api.models.find((x) => x.id === win);
    api.rackLabel.t.textContent = m ? "Picked: " + m.name : "Laya models";
    api.rackLabel.s.textContent = m && scores && scores[win] != null ? `router score ${(+scores[win]).toFixed(2)}` : `${api.models.length} page types`;
    placeRackLabel(m ? api.nodes["m:" + m.id] : null);
    const leds = api.nodes.router && api.nodes.router.leds;
    if (leds) leds.forEach((l, i) => l.classList.toggle("on", !!win && i < 1 + Math.round(5 * (scores && scores[win] != null ? +scores[win] : 0))));
  }
  function placeRackLabel(nd) {
    // the label stays in the clear space below the rack; a small yellow key ties it to the picked model
    api.rackKey.classList.toggle("gone", !nd);
  }
  api.setScores = setScores;
  api.clearScores = function () { setScores(null, null); };
  api.checkChip = function (k, state, detail) {
    const nd = api.nodes.checks; const l = nd.lamps[k]; if (!l) return;
    api.checksSet = true;
    l.classList.remove("ok", "bad", "run", "na");
    if (state) l.classList.add(state);
    nd.state = nd.state || {}; if (state) nd.state[k] = state; else delete nd.state[k];
    const vals = Object.values(nd.state);
    const pass = vals.filter((v) => v === "ok").length, fail = vals.filter((v) => v === "bad").length;
    nd.ls.textContent = vals.length ? `${pass} pass${fail ? ", " + fail + " fail" : ""}${vals.includes("run") ? ", running" : ""}` : "";
  };
  api.parserSites = function (sites) {
    const nd = api.nodes.parser; nd.marks.innerHTML = "";
    sites.slice(0, 6).forEach((s, i) => {
      const g = el("g", { class: "pmark m" + (s.idx % 6), transform: `translate(${(O.parser.lab[0] + i * 15).toFixed(1)},${(O.parser.lab[1] + 26).toFixed(1)})` }, nd.marks);
      g.innerHTML = window.PGIcons.mark(s.idx, 11).replace(/^<svg[^>]*>|<\/svg>$/g, "");
    });
  };

  /* ---------- tokens: a small page rides the rails (yellow: the request) ---------- */
  function edgeFor(from, to) {
    const E = api.edges;
    if (E[from + "-" + to]) return { e: E[from + "-" + to], rev: false };
    if (E[to + "-" + from]) return { e: E[to + "-" + from], rev: true };
    if (to.startsWith("m:")) return { e: E["in:" + to.slice(2)], rev: false };
    if (from.startsWith("m:") && to === "pick") return { e: E["out:" + from.slice(2)], rev: false };
    return null;
  }
  function anchorOf(id) {
    const nd = api.nodes[id]; if (!nd) return null;
    if (id.startsWith("m:")) return P(nd.x, nd.y, 0);
    const o = nd.o; return P(o.x + 0.5, o.y + 0.6, 0);
  }
  function makeToken(rid, kind) {
    const g = el("g", { class: "tok tk-" + (kind || "req") }, gTok);
    const t = { rid, g, kind, queue: [], hop: null, at: null, dieAt: 0 };
    t.shadow = el("ellipse", { class: "shadow", rx: 15, ry: 8 }, g);
    t.body = el("g", null, g);
    const mat = !kind || kind === "req" ? "m-a" : "m-w";
    const pages = kind === "bundle" ? [[-0.08, 0.06, 0], [0, 0, 0.0], [0.08, -0.06, 0]] : [[0, 0, 0]];
    pages.forEach(([dx, dy]) => {
      prism(t.body, [[-0.15, 0], [0.15, 0], [0.15, 0.31], [0.07, 0.39], [-0.15, 0.39]], [dx + 0.015, dy, 0], [0, -1, 0], [0, 0, 1], [-0.03, 0, 0], mat, "tpage");
      const f = decal(t.body, [dx + 0.016, dy + 0.15, 0.39], [0, -1, 0], [0, 0, -1]);
      D2(f, "M0.22,0 L0.22,0.08 L0.3,0.08", "fold"); [0.13, 0.2, 0.27].forEach((v) => L2(f, 0.05, v, 0.24, v, "tline"));
    });
    const o0 = P(0, 0, 0); t.o0 = o0;
    t.h = 4;
    tokens.set(rid, t);
    if (tokens.size > 12) killToken(tokens.keys().next().value, true);
    return t;
  }
  function killToken(rid, now) {
    const t = tokens.get(rid); if (!t) return;
    if (now) { if (t.hop && t.hop.e) t.hop.e.p.classList.remove("hot"); t.g.remove(); tokens.delete(rid); return; }
    t.dieAt = performance.now() + 500 / api.speed; kick();
  }
  function draw(t, p) {
    t.shadow.setAttribute("cx", p[0].toFixed(1)); t.shadow.setAttribute("cy", p[1].toFixed(1));
    t.body.setAttribute("transform", `translate(${(p[0] - t.o0[0]).toFixed(1)},${(p[1] - t.o0[1] - t.h).toFixed(1)})`);
  }
  function placeAt(t, id) { const p = anchorOf(id); if (!p) return; t.at = id; draw(t, p); }
  api.go = function (rid, path, site, kind) {
    let t = tokens.get(rid);
    if (!t) { t = makeToken(rid, kind); placeAt(t, path[0]); }
    t.dieAt = 0;
    let from = t.queue.length ? t.queue[t.queue.length - 1].to : (t.hop ? t.hop.to : t.at);
    for (const to of path) {
      if (to === from) continue;
      const ef = edgeFor(from, to);
      t.queue.push(ef ? { from, to, e: ef.e, rev: ef.rev } : { from, to, jump: true });
      from = to;
    }
    kick();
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
        if (h.jump || !h.e || reduced) { placeAt(t, h.to); flash(h.to); continue; }
        const len = h.e.p.getTotalLength();
        t.hop = Object.assign({ t0: now, dur: Math.max(170, Math.min(620, len * 1.2)) / api.speed / (t.queue.length > 1 ? 2 : 1), len }, h);
        h.e.p.classList.add("hot");
      }
      if (t.hop) {
        const h = t.hop;
        const u = Math.min(1, (now - h.t0) / h.dur);
        const ease = u < 0.5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2;
        const v = h.rev ? 1 - ease : ease;
        const pt = h.e.p.getPointAtLength(v * h.len);
        draw(t, [pt.x, pt.y]);
        if (u >= 1) { h.e.p.classList.remove("hot"); t.hop = null; t.at = h.to; flash(h.to); }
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
    api.kSet = false; api.checksSet = false;
    if (api.nodes.checks) api.nodes.checks.state = {};
    Object.values(api.nodes).forEach((n) => n.g.classList.remove("active", "warn", "err", "serving", "flash", "working"));
    setSub("url", "waiting"); setSub("router", "page type?"); setSub("pick", ""); setSub("result", "–"); setSub("parser", "not written yet");
    setSub("fetch", api.view && api.view.fetchMode === "replay" ? "stored pages" : "live fetch");
    ["samples", "shots", "backend", "laya2"].forEach((k) => api.checkChip(k, null, ""));
    api.checksSet = false;
    api.parserSites([]);
    api.stackSite = null; api.stackSiteObj = null;
    if (api.view) layout(api.view);
  };
  api.writer = function (working, text) {
    const nd = api.nodes.writer; if (!nd) return;
    nd.g.classList.toggle("working", !!working);
    if (text) nd.ls.textContent = clip(text, 30);
  };
  api.setKLabel = function (text) {
    const parts = String(text || "").split(" · ");
    api.ktxt.textContent = parts[0] || ""; api.ktxt2.textContent = parts.slice(1).join(" · ");
    let w = 100; try { w = Math.max(api.ktxt.getComputedTextLength(), api.ktxt2.getComputedTextLength()); } catch (_) {}
    api.kbg.setAttribute("width", Math.ceil(w + 24));
    if (api.kframe) frame(api.kbadge, api.kframe);
  };
  api.setK = function (k, pulse, toGo) {
    api.kSet = true;
    api.setKLabel("K " + k + (toGo == null ? "" : toGo <= 1 ? " · Laya checks the next one" : ` · next check in ${toGo}`));
    if (pulse) { api.kbadge.classList.remove("pulse"); void api.kbadge.getBBox(); api.kbadge.classList.add("pulse"); }
  };
  api.select = function (id) {
    Object.values(api.nodes).forEach((n) => n.g.classList.toggle("sel", n.id === id));
    api.kbadge.classList.toggle("sel", id === "kloop");
  };
  api.focusNode = function (id) { const g = id === "kloop" ? api.kbadge : (api.nodes[id] && api.nodes[id].g); if (g && g.focus) g.focus({ preventScroll: true }); };
  api.event = function () {};
  api.setSub = setSub; api.flash = flash; api.setState = setState;
  window.PGViz3D = api;
})();

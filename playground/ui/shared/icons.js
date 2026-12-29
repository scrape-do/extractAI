/* Line icons for the Scrape.do playground UIs (24 x 24, 1.6 px stroke, round joins). PGIcons.svg(name, cls) returns
   an inline <svg>; the shapes are drawn here, no icon font, no outside file. */
(function () {
  "use strict";
  const P = {
    url: '<path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20V3.5z"/><path d="M14 3.5V8h4"/><path d="M9.5 12.5h5M9.5 15.5h5"/>',
    fetch: '<path d="M12 4v11"/><path d="M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19.5h14"/>',
    router: '<circle cx="5.5" cy="12" r="2"/><path d="M7.5 12h3"/><path d="M10.5 12c3 0 3-6 6-6h2"/><path d="M10.5 12h8"/><path d="M10.5 12c3 0 3 6 6 6h2"/><path d="M16.5 4l2 2-2 2M16.5 10l2 2-2 2M16.5 16l2 2-2 2"/>',
    model: '<rect x="5" y="5" width="14" height="14" rx="2.5"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2.5V5M15 2.5V5M9 19v2.5M15 19v2.5M2.5 9H5M2.5 15H5M19 9h2.5M19 15h2.5"/>',
    pick: '<path d="M4 6.5h10M4 12h10M4 17.5h6"/><path d="m15.5 16 2 2 4-4.5"/>',
    result: '<path d="M6 3.5h12a.5.5 0 0 1 .5.5v16a.5.5 0 0 1-.5.5H6a.5.5 0 0 1-.5-.5V4a.5.5 0 0 1 .5-.5z"/><path d="M8.5 8h3M13.5 8h2M8.5 12h3M13.5 12h2M8.5 16h3M13.5 16h2"/>',
    stack: '<path d="M12 3.5 20.5 8 12 12.5 3.5 8z"/><path d="m3.5 12 8.5 4.5 8.5-4.5"/><path d="m3.5 16 8.5 4.5 8.5-4.5"/>',
    writer: '<path d="M15.5 4.5 19.5 8.5 9 19H5v-4z"/><path d="m13 7 4 4"/><path d="M13.5 20h6"/>',
    checks: '<path d="M12 3 19.5 6v5.5c0 4.4-3.1 8.1-7.5 9.5-4.4-1.4-7.5-5.1-7.5-9.5V6z"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
    parser: '<path d="M13 2.5 5.5 13.5H12l-1 8 7.5-11H12z"/>',
    kloop: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4v4h-4"/><path d="M10 9.5h4l-4 5h4"/>',
    settings: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    play: '<path d="M7 4.5v15l12.5-7.5z"/>',
    demo: '<rect x="3.5" y="4.5" width="17" height="12" rx="1.5"/><path d="m10.5 8 4 2.5-4 2.5z"/><path d="M8 20h8"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="1.5"/>',
    pause: '<path d="M8.5 5.5v13M15.5 5.5v13"/>',
    reset: '<path d="M4.5 12a7.5 7.5 0 1 0 2.3-5.4"/><path d="M4.5 4.5v4.5H9"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
    moon: '<path d="M19.5 14.5A7.5 7.5 0 0 1 9.5 4.5a7.5 7.5 0 1 0 10 10z"/>',
    auto: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor" stroke="none"/>',
    key: '<circle cx="8" cy="12" r="3.5"/><path d="M11.5 12h9M17 12v3.5M20 12v2.5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    close: '<path d="M6 6l12 12M18 6 6 18"/>',
    link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    trash: '<path d="M5 7h14M10 7V4.5h4V7M7 7l1 13h8l1-13"/>',
    bolt: '<path d="M13 2.5 5.5 13.5H12l-1 8 7.5-11H12z"/>',
    list: '<path d="M8.5 6.5h11M8.5 12h11M8.5 17.5h11"/><circle cx="4.5" cy="6.5" r=".8" fill="currentColor"/><circle cx="4.5" cy="12" r=".8" fill="currentColor"/><circle cx="4.5" cy="17.5" r=".8" fill="currentColor"/>',
    code: '<path d="m8.5 7-5 5 5 5M15.5 7l5 5-5 5"/>',
    doc: '<path d="M7 3.5h7l4 4V20a.5.5 0 0 1-.5.5h-10A.5.5 0 0 1 7 20V3.5z"/><path d="M14 3.5V8h4"/>',
    copy: '<rect x="8.5" y="8.5" width="11" height="11" rx="1.5"/><path d="M15.5 8.5v-3a1 1 0 0 0-1-1h-9a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h3"/>',
    arrow: '<path d="M5 12h13M13 6l6 6-6 6"/>',
    chev: '<path d="m9 6 6 6-6 6"/>',
    info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.5v.5"/>',
    globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.6 3.5 5.4 3.5 8.5s-1.1 5.9-3.5 8.5c-2.4-2.6-3.5-5.4-3.5-8.5S9.6 6.1 12 3.5z"/>',
    shot: '<rect x="3.5" y="5.5" width="17" height="13" rx="1.5"/><path d="M7 9h4v3H7z"/><path d="M13 9.5h4M13 12.5h4M7 15h10"/>'
  };
  function svg(name, cls) {
    const body = P[name] || P.doc;
    return `<svg class="ico${cls ? " " + cls : ""}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${body}</svg>`;
  }
  /* the site marks: a shape per site, so three sites read apart without colour */
  const SHAPES = ["circle", "square", "diamond", "triangle", "hex", "plus"];
  function mark(i, size) {
    const s = size || 12, h = s / 2, k = SHAPES[(i || 0) % SHAPES.length];
    let d;
    if (k === "circle") d = `<circle cx="${h}" cy="${h}" r="${h - 1}"/>`;
    else if (k === "square") d = `<rect x="1" y="1" width="${s - 2}" height="${s - 2}" rx="1"/>`;
    else if (k === "diamond") d = `<path d="M${h} 0.5 ${s - 0.5} ${h} ${h} ${s - 0.5} 0.5 ${h}z"/>`;
    else if (k === "triangle") d = `<path d="M${h} 1 ${s - 0.8} ${s - 1.2} 0.8 ${s - 1.2}z"/>`;
    else if (k === "hex") d = `<path d="M${s * 0.25} 1 ${s * 0.75} 1 ${s - 0.5} ${h} ${s * 0.75} ${s - 1} ${s * 0.25} ${s - 1} 0.5 ${h}z"/>`;
    else d = `<path d="M${s * 0.36} 0.5h${s * 0.28}v${s * 0.36}h${s * 0.36}v${s * 0.28}h-${s * 0.36}v${s * 0.36}h-${s * 0.28}v-${s * 0.36}H0.5v-${s * 0.28}h${s * 0.36}z"/>`;
    return `<svg class="mark" width="${s}" height="${s}" viewBox="0 0 ${s} ${s}" fill="currentColor" aria-hidden="true" focusable="false">${d}</svg>`;
  }
  window.PGIcons = { svg, mark, SHAPES, names: Object.keys(P) };
})();

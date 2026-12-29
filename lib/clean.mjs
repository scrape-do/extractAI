// HTML -> compact text the model can read cheaply.
// Keeps: <title>, meta description / og:* / product:* tags, JSON-LD blocks, visible body text
// with light structure (headings, list items, image alts). Drops everything else.

const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ', '#39': "'", hellip: '...', ndash: '-', mdash: '-', copy: '(c)', reg: '(R)', euro: 'EUR', pound: 'GBP', yen: 'JPY' };

export function decode(s) {
  return s
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => safeChar(parseInt(h, 16)))
    .replace(/&#(\d+);/g, (_, d) => safeChar(parseInt(d, 10)))
    .replace(/&([a-z0-9#]+);/gi, (m, n) => ENTITIES[n.toLowerCase()] ?? m);
}
const safeChar = (n) => { try { return String.fromCodePoint(n); } catch { return ''; } };

function attr(tag, name) {
  const m = tag.match(new RegExp(`\\s${name}\\s*=\\s*("([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i'));
  return m ? decode(m[2] ?? m[3] ?? m[4] ?? '') : null;
}

export function cleanHtml(html, { maxChars = 24000 } = {}) {
  const out = [];
  const title = html.match(/<title[^>]*>([\s\S]*?)<\/title>/i);
  if (title) out.push(`TITLE: ${decode(title[1]).replace(/\s+/g, ' ').trim()}`);

  // meta tags worth keeping (prices often live in og:/product: tags)
  const metas = [];
  for (const m of html.matchAll(/<meta\b[^>]*>/gi)) {
    const key = attr(m[0], 'property') || attr(m[0], 'name') || attr(m[0], 'itemprop');
    const val = attr(m[0], 'content');
    if (!key || !val) continue;
    if (/^(description|og:|product:|twitter:(title|description)|price|priceCurrency|availability|author|article:)/i.test(key)) {
      metas.push(`${key}: ${val.replace(/\s+/g, ' ').trim()}`);
    }
  }
  if (metas.length) out.push('META:\n' + [...new Set(metas)].slice(0, 40).join('\n'));

  // JSON-LD: structured data the site already publishes; minified to save tokens
  const ld = [];
  for (const m of html.matchAll(/<script[^>]*type\s*=\s*["']?application\/ld\+json["']?[^>]*>([\s\S]*?)<\/script>/gi)) {
    const raw = m[1].trim();
    try { ld.push(JSON.stringify(JSON.parse(raw))); } catch { ld.push(raw.replace(/\s+/g, ' ')); }
  }
  if (ld.length) out.push('JSON-LD:\n' + ld.join('\n').slice(0, Math.floor(maxChars / 3)));

  let body = (html.match(/<body[^>]*>([\s\S]*)<\/body>/i) || [, html])[1];
  body = body
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<(script|style|noscript|svg|iframe|template|canvas|select|form|nav|footer)\b[\s\S]*?<\/\1>/gi, ' ')
    // ratings are often only in a class name ("star-rating Three", "rating-4-5")
    .replace(/<[a-z]+\b[^>]*\sclass\s*=\s*["']([^"']*(?:rating|stars?)[^"']*)["'][^>]*>/gi, (t, c) => ` [${c.trim()}] `)
    .replace(/<img\b[^>]*>/gi, (t) => { const a = attr(t, 'alt'); return a && a.trim() ? ` [img: ${a.trim()}] ` : ' '; })
    .replace(/<h([1-6])\b[^>]*>/gi, (_, n) => `\n${'#'.repeat(Number(n))} `)
    .replace(/<li\b[^>]*>/gi, '\n- ')
    .replace(/<(td|th)\b[^>]*>/gi, ' | ')
    .replace(/<\/?(p|div|section|article|header|main|aside|ul|ol|tr|table|br|hr|h[1-6]|dl|dt|dd|blockquote|figure|figcaption)\b[^>]*>/gi, '\n')
    .replace(/<[^>]+>/g, ' ');
  body = decode(body);

  const lines = [];
  let prev = '';
  for (let line of body.split('\n')) {
    line = line.replace(/[ \t ]+/g, ' ').trim();
    if (!line || line === prev || /^[-|#\s]+$/.test(line)) continue;
    lines.push(line);
    prev = line;
  }
  out.push('PAGE TEXT:\n' + lines.join('\n'));

  let text = out.join('\n\n');
  const truncated = text.length > maxChars;
  if (truncated) text = text.slice(0, maxChars) + '\n[...truncated]';
  return { text, chars: text.length, originalChars: html.length, truncated };
}

// URL -> pattern used as the schema cache key. IDs, long slugs and numbers become "*".
export function urlPattern(rawUrl) {
  const u = new URL(rawUrl);
  const host = u.hostname.replace(/^www\./, '');
  const segs = u.pathname.split('/').filter(Boolean).map((s) => {
    if (/\d/.test(s)) return '*';
    if (s.length > 24 || (s.match(/[-_]/g) || []).length >= 2) return '*';
    return s.toLowerCase();
  });
  return host + '/' + segs.join('/');
}

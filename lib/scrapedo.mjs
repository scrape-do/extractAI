// Plain Scrape.do API call: returns the target page's HTML plus the scrape.do-* response headers.
export async function scrape({ token, url, superProxy = false, render = false, geoCode, timeoutMs = 120000 }) {
  if (!token) throw new Error('Scrape.do token is required');
  const params = new URLSearchParams({ token, url });
  if (superProxy) params.set('super', 'true');
  if (render) params.set('render', 'true');
  if (geoCode) params.set('geoCode', geoCode);

  const t0 = Date.now();
  const res = await fetch('https://api.scrape.do/?' + params, { signal: AbortSignal.timeout(timeoutMs) });
  const html = await res.text();
  const headers = {};
  for (const [k, v] of res.headers) if (k.toLowerCase().startsWith('scrape.do-')) headers[k] = v;
  return { status: res.status, ok: res.ok, html, headers, ms: Date.now() - t0 };
}

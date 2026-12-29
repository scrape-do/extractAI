# Node.js

There is no package to install. The [HTTP API](../http-api.md) and `fetch` are enough. Start `extractai serve` first, then
save this as `extractai.mjs`:

```js
const service = process.env.EXTRACTAI_URL ?? "http://127.0.0.1:8080";
const key = process.env.EXTRACTAI_API_KEY;

export async function readPage(url, options = {}) {
  const response = await fetch(`${service}/v1/parse`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(key && { Authorization: `Bearer ${key}` }) },
    body: JSON.stringify({ url, ...options }),
  });
  const page = await response.json();
  if (page.error) throw new Error(`${page.error.code}: ${page.error.message}`);
  return page;
}
```

```js
import { readPage } from "./extractai.mjs";

const page = await readPage("https://aiwebscraping.com/samples/product/", { type: "product" });
console.log(page.data.title, page.data.price);
```

The options are the settings of the [HTTP API](../http-api.md#what-you-can-send): `type`, `html`, `render`, `country` and so
on.

## Many pages

Four at a time is a good number:

```js
const urls = ["https://blog.python.org/", "https://aiwebscraping.com/samples/product/"];

const results = [];
for (let i = 0; i < urls.length; i += 4) {
  results.push(...(await Promise.allSettled(urls.slice(i, i + 4).map((url) => readPage(url)))));
}
```

## Types for TypeScript

```ts
export type Page = {
  url: string | null;
  type: string | null;
  data: Record<string, unknown>;
  confidence: Record<string, number>;
  meta: { fetched_with?: string; credits?: number; type_confidence?: number; warning?: string };
};
```

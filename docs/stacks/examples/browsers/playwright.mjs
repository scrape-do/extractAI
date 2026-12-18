// Playwright (Node): the same as puppeteer.mjs with Playwright's API.
//
//   node playwright.mjs http://127.0.0.1:8777/journal/winter-running.html news_article
//
// BROWSER_CHANNEL=chrome uses an installed Chrome (playwright-core); the `playwright` package can install its own.
import { chromium } from "playwright-core";
import { Client, record } from "../scrape-ai-client.mjs";

const ai = new Client();
const [url, pageType] = process.argv.slice(2);

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || undefined });
try {
  const page = await browser.newPage();
  await page.goto(url, { waitUntil: "networkidle", timeout: 60_000 });
  const answer = await ai.parse(await page.content(), page.url(), pageType);
  console.log(JSON.stringify(record(answer, page.url())));
} finally {
  await browser.close();
}

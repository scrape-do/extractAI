// Puppeteer (Node): render a page in a browser, then hand the rendered HTML to scrape-ai.
//
//   node puppeteer.mjs http://127.0.0.1:8777/journal/winter-running.html news_article
//
// With puppeteer-core, set CHROME_PATH to an installed Chrome; the full `puppeteer` package brings its own browser.
import puppeteer from "puppeteer-core";
import { Client, record } from "../scrape-ai-client.mjs";

const ai = new Client();
const [url, pageType] = process.argv.slice(2);

const browser = await puppeteer.launch({ executablePath: process.env.CHROME_PATH, headless: true });
try {
  const page = await browser.newPage();
  await page.goto(url, { waitUntil: "networkidle0", timeout: 60_000 });
  const html = await page.content();            // the DOM after scripts ran
  const answer = await ai.parse(html, page.url(), pageType);
  console.log(JSON.stringify(record(answer, page.url())));
} finally {
  await browser.close();
}

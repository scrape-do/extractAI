// Crawlee (Node): a CheerioCrawler follows the links; each post's HTML goes to scrape-ai; results go to the dataset.
//
//   node crawlee_cheerio.mjs http://127.0.0.1:8777/journal/
//
// The same request handler works in a PlaywrightCrawler or PuppeteerCrawler: send `await page.content()` instead
// of `body`. maxConcurrency bounds the calls to scrape-ai too, because the handler waits for each parse.
import { CheerioCrawler, Dataset } from "crawlee";
import { Client, ScrapeAIError, record } from "../scrape-ai-client.mjs";

const ai = new Client();

const crawler = new CheerioCrawler({
  maxConcurrency: 2,                        // one service process parses one page at a time
  requestHandlerTimeoutSecs: 300,           // a parse can wait behind the ones queued before it
  async requestHandler({ request, body, enqueueLinks, log }) {
    if (request.label !== "POST") {
      await enqueueLinks({ selector: "a.post-link", label: "POST" });
      return;
    }
    try {
      const answer = await ai.parse(body.toString(), request.loadedUrl, "news_article");
      const row = record(answer, request.loadedUrl);
      if (row.review.length) log.info(`review ${request.loadedUrl}: ${row.review.join(", ")}`);
      await Dataset.pushData(row);
    } catch (e) {
      if (!(e instanceof ScrapeAIError) || e.retryable) throw e;   // Crawlee retries the request
      await Dataset.pushData({ url: request.loadedUrl, error: e.message });
    }
  },
});

await crawler.run([process.argv[2]]);

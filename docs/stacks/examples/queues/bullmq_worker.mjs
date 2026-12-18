// BullMQ (Node): a worker that sends each job's page to scrape-ai.
//
//   node bullmq_worker.mjs                                   # REDIS_URL, default redis://localhost:6379
//   await new Queue("scrape-ai", { connection }).add("page", { url, html, pageType: "news_article" },
//                                                     { attempts: 5, backoff: { type: "exponential", delay: 5000 } });
//
// A job that throws is retried by BullMQ (attempts, backoff); processPage throws only on errors worth retrying.
import { pathToFileURL } from "node:url";
import { Client, record } from "../scrape-ai-client.mjs";

const ai = new Client({ retries: 0 });            // BullMQ does the retrying

export async function processPage(job) {
  const { url, html, pageType } = job.data;
  try {
    return record(await ai.parse(html, url, pageType), url);
  } catch (e) {
    if (e.retryable) throw e;
    return { url, page_type: pageType, error: e.message };   // 400, 413, 500: retrying will not help
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {   // run as a script
  const { Worker } = await import("bullmq");
  const { default: IORedis } = await import("ioredis");          // installed with bullmq
  const connection = new IORedis(process.env.REDIS_URL || "redis://localhost:6379", { maxRetriesPerRequest: null });
  new Worker("scrape-ai", processPage, { connection, concurrency: 2 });  // one service process parses one page at a time
}

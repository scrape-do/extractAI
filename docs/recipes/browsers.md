# Browsers: Playwright, Puppeteer, Selenium

Use this when you already drive a browser, or when a page needs a click or a scroll before it shows what you want. Load the
page, then hand its HTML to extractAI.

The examples read the front page of a blog, which is a list, so they need that model. Add it, then start the
[service](../http-api.md):

```bash
extractai models add list
extractai serve
```

If you only need the JavaScript to run, there is a shorter way: [let Scrape.do render the page](../scrape-do.md).

## Playwright

```python
from extractai import ExtractAI
from playwright.sync_api import sync_playwright

ai = ExtractAI()

with sync_playwright() as p:
    browser = p.chromium.launch()
    tab = browser.new_page()
    tab.goto("https://blog.python.org/")
    page = ai.parse(tab.url, html=tab.content())
    browser.close()

for item in page["items"]:
    print(item["title"], item["url"])
```

## Selenium

```python
from extractai import ExtractAI
from selenium import webdriver

driver = webdriver.Chrome()
driver.get("https://blog.python.org/")
page = ExtractAI().parse(driver.current_url, html=driver.page_source)
driver.quit()
```

## Puppeteer

```js
import puppeteer from "puppeteer";

const browser = await puppeteer.launch();
const tab = await browser.newPage();
await tab.goto("https://blog.python.org/", { waitUntil: "networkidle2" });

const response = await fetch("http://127.0.0.1:8080/v1/parse", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ url: tab.url(), html: await tab.content() }),
});
await browser.close();

const page = await response.json();
console.log(page.type, page.data);
```

> Wait until the values are on the screen before you take the HTML. When a price loads late, wait for it:
> `tab.wait_for_selector(".price")`.

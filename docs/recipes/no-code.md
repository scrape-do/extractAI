# No-code tools: n8n, Make, Zapier, Google Sheets

Every tool that can send an HTTP request can use extractAI. The tool has to reach the service, so:

| Your tool runs | Then |
|---|---|
| on the same computer, such as your own n8n | `extractai serve`, and the address is `http://127.0.0.1:8080` |
| in Docker on the same computer | [run extractAI in Docker](../docker.md) in the same network, and the address is `http://extractai:8080` |
| in the cloud, such as Make, Zapier or Google Sheets | [put extractAI on a server](servers.md) with a key and HTTPS |

## The request

These are the settings for n8n's "HTTP Request", Make's "Make a request" and Zapier's "Webhooks" steps:

| Setting | Value |
|---|---|
| Method | `POST` |
| URL | `http://127.0.0.1:8080/v1/parse`, or your server's address |
| Header | `Authorization`: `Bearer <your key>`, when the service has a key |
| Body type | JSON |
| Body | `{"url": "https://..."}` with the address from the step before |
| Timeout | 300 seconds, if the tool has such a setting |

The values are in the answer under `data`, for example `data.title` and `data.price`.

In n8n, the address of the step before goes into the body like this:

```
{"url": "{{ $json.url }}"}
```

## Google Sheets

This adds a function `=EXTRACT(A2, "price")` to a sheet. Open Extensions, then Apps Script, and paste:

```js
function EXTRACT(url, field) {
  const response = UrlFetchApp.fetch("https://extractai.example.com/v1/parse", {
    method: "post",
    contentType: "application/json",
    headers: { Authorization: "Bearer " + PropertiesService.getScriptProperties().getProperty("EXTRACTAI_API_KEY") },
    payload: JSON.stringify({ url: url }),
    muteHttpExceptions: true,
  });
  const page = JSON.parse(response.getContentText());
  return page.error ? page.error.message : page.data[field];
}
```

Put your server's address into the second line, and your key into the project settings under "Script properties" as
`EXTRACTAI_API_KEY`. Google stops a function after 30 seconds, so use this for some rows, not for thousands. For long lists,
`extractai parse links.txt --out products.csv` and an import are faster.

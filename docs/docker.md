# Docker

```bash
docker run -d --name extractai --restart unless-stopped \
  -p 127.0.0.1:8080:8080 \
  -v extractai:/data \
  -e EXTRACTAI_TYPES=product,article \
  ghcr.io/scrape-do/extractai:1
```

In PowerShell, on one line:

```powershell
docker run -d --name extractai --restart unless-stopped -p 127.0.0.1:8080:8080 -v extractai:/data -e EXTRACTAI_TYPES=product,article ghcr.io/scrape-do/extractai:1
```

The first start downloads the models you named, about 650 MB each, into the volume `extractai`. Watch it with
`docker logs -f extractai`. When `http://127.0.0.1:8080/healthz` says `ready`, use it like any other
[extractAI service](http-api.md):

```bash
curl http://127.0.0.1:8080/v1/parse \
  -H "Content-Type: application/json" \
  -d '{"url": "https://aiwebscraping.com/samples/product/"}'
```

## With Compose

Take [compose.yaml](../compose.yaml), change the page types if you like, and run:

```bash
docker compose up -d
```

## Settings

| Variable | What it does |
|---|---|
| `EXTRACTAI_TYPES` | the [page types](page-types.md) to download and load first, or `all`. `product` when you say nothing |
| `SCRAPE_DO_TOKEN` | opens pages through [Scrape.do](scrape-do.md) |
| `EXTRACTAI_API_KEY` | callers must send this key |
| `EXTRACTAI_COUNTRY` | the country Scrape.do opens pages from, for example `us` |
| `EXTRACTAI_MAX_LOADED` | how many models stay in memory. Worked out from the memory of the container when you say nothing |
| `EXTRACTAI_TIMEOUT` | seconds a page may take, 120 by default |

Give the container 6 GB of memory for one page type, 10 GB for two, and about 3 GB more for each further one. With less it
still works, but it has to swap models, which takes a few seconds each time.

## Let other computers use it

The command above answers on this computer only. To open it up, set a key and publish the port on every address:

```bash
docker run -d --name extractai --restart unless-stopped -p 8080:8080 -v extractai:/data \
  -e EXTRACTAI_TYPES=product,article \
  -e EXTRACTAI_API_KEY="a long random text" \
  ghcr.io/scrape-do/extractai:1
```

Callers then send the header `Authorization: Bearer a long random text`. Over plain HTTP anyone on the way can read that key,
so outside your own network [put HTTPS in front](recipes/servers.md#reach-it-from-outside-with-https).

## With an NVIDIA GPU

The published image uses the processor. For a GPU, build your own from a copy of this repository and hand it the card:

```bash
docker build --build-arg DEVICE=cuda -t extractai:cuda .
docker run -d --name extractai --restart unless-stopped --gpus all -p 127.0.0.1:8080:8080 -v extractai:/data \
  -e EXTRACTAI_TYPES=product,article extractai:cuda
```

The computer needs NVIDIA driver 580 or newer and the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

## Update

```bash
docker pull ghcr.io/scrape-do/extractai:1
docker rm -f extractai
```

Then run the first command again. The models stay in the volume.

## Remove

```bash
docker rm -f extractai
docker volume rm extractai
```

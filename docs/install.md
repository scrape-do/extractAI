# Install

## What you need

| Your computer | What extractAI needs |
|---|---|
| System | 64-bit Linux, Windows, or a Mac with Apple silicon |
| Memory | 8 GB. With more, [more page types stay loaded at the same time](how-it-works.md#how-much-memory-it-uses) |
| Disk | 3 GB for one page type, 4 GB for two, 0.7 GB for each one after that |
| GPU | Not needed. An NVIDIA GPU with 6 GB or more makes it about ten times faster and takes 3 to 5 GB more disk |

You don't need Python. The installer brings its own. On a Mac with an Intel processor, on Alpine Linux and on Windows with an
ARM processor, use [Docker](docker.md).

## Run the installer

**macOS and Linux**

```bash
curl -fsSL https://aiwebscraping.com/install.sh | bash
```

**Windows**, in PowerShell

```powershell
irm https://aiwebscraping.com/install.ps1 | iex
```

It asks a few questions:

1. **Which pages do you want to read?** Products, lists, articles, job ads and so on. Each one is a model of about
   650 MB. You can add more later.
2. **Where should it run?** Only asked when you have an NVIDIA GPU it can use.
3. **How should it open web pages?** Through [Scrape.do](scrape-do.md) with a free token, or from your own computer.

Then it says how much it will download and waits for your OK. The rest takes a few minutes. If you chose products, it ends
by reading a sample page, so you see it work.

Everything goes into one folder, `~/.extractai`. No administrator rights are needed. Outside that folder there is only the
`extractai` command in `~/.local/bin`, and the entry that puts `~/.local/bin` on your PATH.

> The installers are plain scripts. If you like to read before you run:
> [install.sh](../install.sh), [install.ps1](../install.ps1). Every file they download is checked against a known
> checksum, with one exception: PyTorch for NVIDIA GPUs on Linux comes straight from PyTorch's own server.

## Install without questions

For servers, scripts and AI agents, give the answers in the command:

```bash
curl -fsSL https://aiwebscraping.com/install.sh | bash -s -- --yes --types product,article
```

```powershell
& ([scriptblock]::Create((irm https://aiwebscraping.com/install.ps1))) --yes --types product,article
```

| Option | What it does |
|---|---|
| `--yes` | asks nothing |
| `--types product,article` | the [page types](page-types.md) to install, or `all`. Without it you get `product` |
| `--device cpu` | leaves the GPU alone. Without it, an NVIDIA GPU is used when there is one |
| `--direct` | always opens pages from this computer, never through Scrape.do |

## Install on another disk

Say where before you run the installer. On macOS and Linux:

```bash
export EXTRACTAI_HOME=/mnt/big/extractai
curl -fsSL https://aiwebscraping.com/install.sh | bash
```

On Windows:

```powershell
$env:EXTRACTAI_HOME = "D:\extractai"
irm https://aiwebscraping.com/install.ps1 | iex
```

Afterwards the `extractai` command finds its folder by itself. To move an installation, run `extractai uninstall` first, then
install again.

## Install with pip

If you prefer to manage Python yourself, use Python 3.13:

```bash
pip install extractai
extractai setup
```

`pip install extractai` on its own is only the small [Python client](python.md), without any models. `extractai setup`
asks the same questions as the installer and downloads the rest.

## Install with Docker

See [Docker](docker.md).

## Add or remove page types

```bash
extractai models                  # what is installed
extractai models add job hotel
extractai models remove hotel
```

## Update

Run the installer again. It replaces the program and keeps your settings and your token. Models are only downloaded again
when there are newer ones. `extractai update` prints the line for your computer.

## Remove

```bash
extractai uninstall
```

Windows can't delete a program while it runs, so there it ends with one line for you to paste.

## Check the installation

```console
$ extractai doctor
  ok  extractAI 1.0.0, Python 3.13.18, Linux x86_64, 14.9 GB memory
   .  folder: /home/ana/.extractai
  ok  engine installed (PyTorch for cpu)
  ok  models: product, article
  ok  page-type detector installed
   .  28.9 GB free on this disk
  ok  Scrape.do: token works, 1,000 credits left this month
   .  service: not running. Start it with: extractai serve

Everything works.
```

Something else on your screen? [Troubleshooting](troubleshooting.md).

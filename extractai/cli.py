"""The `extractai` command."""
from __future__ import annotations

import argparse
import errno
import json
import os
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from . import __version__, config, show, tui
from .client import ExtractAI, ExtractAIError
from .config import SetupError
from .page_types import NAMES, ROUTER, resolve

INSTALL_SH = "https://aiwebscraping.com/install.sh"
INSTALL_PS1 = "https://aiwebscraping.com/install.ps1"
EXAMPLES = """examples:
  extractai setup                                     choose page types and download them
  extractai parse https://shop.example.com/lamp       read one page
  extractai parse urls.txt --out results.csv          read every address in a file
  extractai parse page.html --type product            read a saved page
  extractai serve                                     start the HTTP API on port 8080

guides: https://github.com/scrape-do/extractAI/tree/main/docs"""


# ---------------------------------------------------------------- parse

Reader = Callable[[Optional[str], Optional[str]], Dict[str, Any]]       # (url, html) -> answer
Pages = List[Tuple[Optional[str], Optional[Path]]]                       # (address, file); one of them can be missing
SETTLED = ("not_found", "bad_url", "not_html", "too_large")              # errors a second try would only repeat


def _pages(inputs: List[str], address: Optional[str]) -> Pages:
    """Addresses, HTML files, folders of them, a list with one address per line, or - for HTML on standard input."""
    from .fetch import decode
    pages: Pages = []
    for text in inputs:
        path = Path(text)
        if text == "-":
            pages.append((address, Path("-")))
        elif text.startswith(("http://", "https://")):
            pages.append((text, None))
        elif path.is_dir():
            pages += [(address, p) for p in sorted(path.rglob("*.htm*"))]
        elif path.is_file():
            content = decode(path.read_bytes()).lstrip()
            if path.suffix.lower() == ".txt" or content.startswith(("http://", "https://")):
                lines = [ln.strip() for ln in content.splitlines() if ln.strip() and not ln.startswith("#")]
                pages += [(ln if "://" in ln else "https://" + ln, None) for ln in lines]
            elif "<" in content or path.suffix.lower().startswith(".htm"):
                pages.append((address, path))
            else:
                raise SetupError("%s is neither HTML nor a list of addresses" % text, "A list is a .txt file with one address per line.")
        elif "." in text and "/" not in text.split(".")[0] and not path.suffix.lower().startswith(".htm"):
            pages.append(("https://" + text, None))
        else:
            raise SetupError("%s is not a web address, a file or a folder" % text)
    if not pages:
        raise SetupError("there is nothing to read in: %s" % " ".join(inputs))
    return pages


def _html(path: Optional[Path]) -> Optional[str]:
    from .fetch import decode
    if path is None:
        return None
    return decode(sys.stdin.buffer.read() if str(path) == "-" else path.read_bytes())


def _running(cfg: Dict[str, Any]) -> Optional[ExtractAI]:
    """The service on this computer, when there is one."""
    try:
        socket.create_connection(("127.0.0.1", int(cfg["port"])), timeout=0.3).close()
        client = ExtractAI("http://127.0.0.1:%s" % cfg["port"], timeout=5)
        return client if client.health().get("status") == "ready" else None
    except (OSError, ExtractAIError):
        return None


def _service(cfg: Dict[str, Any]) -> Optional[ExtractAI]:
    """A service that is already running answers faster: its models are loaded. One with a key this terminal does not
    have is left alone."""
    url = os.environ.get("EXTRACTAI_URL")
    if url:
        return ExtractAI(url)
    client = _running(cfg)
    try:
        if client:
            client.types()
            client.timeout = 300
        return client
    except ExtractAIError:
        return None


def parse(a: argparse.Namespace) -> int:
    cfg = config.load()
    pages = _pages(a.page, a.url)
    a.type = resolve(a.type)
    out = Path(a.out) if a.out else None
    if out:
        _can_save(out)
        if out.exists() and _rest(out).resolve() in [Path(x).resolve() for x in a.page]:
            raise SetupError("%s holds the pages you already have" % out, "Give the rest a name of its own: --out %s" % _next(out))
    fetch = "direct" if a.direct else cfg["fetch"]
    table = not a.json and not a.out and sys.stdout.isatty()
    status = tui.Status() if table or a.out else lambda text: None
    client, pool = _service(cfg), None
    if client:
        def read(url: Optional[str], html: Optional[str]) -> Dict[str, Any]:
            return client.parse(url, html=html, type=a.type, render=a.render, country=a.country, residential=a.residential,
                                fetch=fetch, details=a.details)._answer
    else:
        from . import runtime
        from .pool import Pool
        from .reader import read as read_page
        if runtime.engine_missing():
            raise SetupError("extractAI is not set up on this computer yet", "Run: extractai setup")
        pool = Pool(on_load=lambda name, seconds: status("" if seconds else "Loading the %s model ..." % name))

        def read(url: Optional[str], html: Optional[str]) -> Dict[str, Any]:
            return read_page(pool, url, html, a.type, fetch, a.render, a.residential, a.country, a.details, cfg["timeout"], True)
    answers: List[Dict[str, Any]] = []
    failed, began, stopped = 0, time.time(), False
    try:
        for i, answer in enumerate(_read_all(read, pages, a.workers), 1):
            if hasattr(status, "clear"):
                status.clear()
            failed += "error" in answer
            answers.append(answer)
            if table:
                print(("\n" if i > 1 else "") + show.screen(answer, waited=time.time() - began if pool and len(pages) == 1 else None))
            elif not a.out:
                print(json.dumps(answer, ensure_ascii=False, indent=2 if len(pages) == 1 else None), flush=True)
            elif len(pages) > 1:
                status("%d of %d pages" % (i, len(pages)))
    except KeyboardInterrupt:
        if pool:
            pool.close(now=True)
        if not out or not answers:
            raise
        stopped = True                              # what was read so far is saved
    finally:
        if hasattr(status, "clear"):
            status.clear()
        if pool:
            pool.close()
    if out:
        saved, left = _save(out, answers), _left(pages, answers)
        done = len(answers) - failed
        print("%s%d page%s read, %d failed: %s" % ("Stopped. " if stopped else "", done, "" if done == 1 else "s", failed, saved), file=sys.stderr)
        if left:
            _rest(out).write_text("\n".join(left) + "\n", encoding="utf-8")
            print("%s: %d address%s, saved in %s" % ("Not read yet" if stopped else "Worth another try", len(left),
                                                     "" if len(left) == 1 else "es", _rest(out)), file=sys.stderr)
    return 130 if stopped else 1 if failed else 0


def _left(pages: Pages, answers: List[Dict[str, Any]]) -> List[str]:
    """The addresses to read again: those that failed, unless the page is gone for good, and those nobody got to."""
    again = [url for (url, path), x in zip(pages, answers) if not path and x.get("error") and x["error"]["code"] not in SETTLED]
    return [url for url in again + [url for url, path in pages[len(answers):] if not path] if url]


def _read_all(read: Reader, pages: Pages, workers: int) -> Iterator[Dict[str, Any]]:
    def one(page: Tuple[Optional[str], Optional[Path]]) -> Dict[str, Any]:
        url, path = page
        try:
            return read(url, _html(path))
        except Exception as e:                      # noqa: BLE001 (one bad page must not end a long run)
            if hasattr(e, "code"):
                error = {"code": e.code, "message": e.message, "hint": e.hint, "credits": getattr(e, "credits", 0)}     # type: ignore[attr-defined]
            elif isinstance(e, OSError):
                error = {"code": "file_error", "message": str(e)}
            else:
                error = {"code": "unexpected", "message": config.hide_token("%s: %s" % (type(e).__name__, e)), "hint": config.REPORT}
            return {"url": url or str(path), "type": None, "data": {}, "error": {k: v for k, v in error.items() if v}}
    if len(pages) == 1 or workers < 2:
        yield from map(one, pages)
        return
    threads = ThreadPoolExecutor(max_workers=workers)
    try:
        for page in [threads.submit(one, p) for p in pages]:
            while not page.done():
                wait([page], timeout=0.5)           # in short steps, because Windows hears Ctrl+C only in between
            yield page.result()
    finally:
        threads.shutdown(wait=False, cancel_futures=True)


def _rest(out: Path) -> Path:
    """products.csv -> products.left.txt, the addresses to read again."""
    return out.with_name(out.stem + ".left.txt")


def _next(path: Path) -> Path:
    """products.csv -> products-2.csv, or the first number that is free."""
    return next(p for p in (path.with_name("%s-%d%s" % (path.stem, n, path.suffix)) for n in range(2, 10000)) if not p.exists())


def _can_save(path: Path) -> None:
    """Asked before the first page is read: a typing error in the name must not cost an hour of reading."""
    if path.suffix.lower() not in (".csv", ".json", ".jsonl"):
        raise SetupError("--out needs a name that ends in .csv, .json or .jsonl")
    if not path.parent.is_dir():
        raise SetupError("the folder %s does not exist" % path.parent)
    new = not path.exists()
    try:
        path.open("ab").close()
    except OSError as e:
        raise SetupError("%s cannot be written: %s" % (path, e.strerror or e), "Is it open in another program, such as Excel?") from None
    if new:
        path.unlink()


def _save(path: Path, answers: List[Dict[str, Any]]) -> Path:
    """-> the file they are in: one beside it when the file was opened in Excel in the meantime, which locks it."""
    kind = path.suffix.lower()
    if kind == ".csv":
        text = "\ufeff" + show.as_csv(answers)          # Excel reads UTF-8 only with this mark
    elif kind == ".jsonl":
        text = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in answers)
    else:
        text = json.dumps(answers if len(answers) != 1 else answers[0], ensure_ascii=False, indent=2) + "\n"
    for place in (path, _next(path)):
        try:
            place.write_text(text, encoding="utf-8", newline="")
            return place
        except PermissionError:
            continue
        except OSError as e:
            raise SetupError("%s cannot be written: %s" % (place, e.strerror or e)) from None
    raise SetupError("%s cannot be written" % path, "Is it open in another program, such as Excel?")


# ---------------------------------------------------------------- serve

def _check_port(host: str, port: int) -> None:
    """Say so before minutes of loading when the address cannot be used."""
    try:
        family, kind, proto, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
        with socket.socket(family, kind, proto) as probe:
            if os.name != "nt":             # a service stopped a moment ago does not count, the server ignores it too
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(address)
    except socket.gaierror:
        raise SetupError("%s is not an address of this computer" % host, "Use --host 127.0.0.1 or --host 0.0.0.0") from None
    except OSError as e:
        if e.errno == errno.EADDRNOTAVAIL:
            raise SetupError("%s is not an address of this computer" % host, "Use --host 127.0.0.1 or --host 0.0.0.0") from None
        if e.errno == errno.EACCES and os.name != "nt":
            raise SetupError("port %d needs administrator rights" % port, "Choose one above 1024: extractai serve --port 8080") from None
        raise SetupError("port %d is taken by another program" % port, "Choose another one: extractai serve --port %d" % (port + 1)) from None


def _example(base: str, key: bool, powershell: bool) -> str:
    """A first request that works when it is copied into the terminal."""
    page = '{"url": "https://aiwebscraping.com/samples/product/"}'
    if powershell:
        return "(irm %s/v1/parse -Method Post -ContentType application/json%s `\n    -Body '%s').data" % (
            base, ' -Headers @{Authorization = "Bearer $env:EXTRACTAI_API_KEY"}' if key else "", page)
    return "curl %s/v1/parse -H \"Content-Type: application/json\"%s \\\n    -d '%s'" % (
        base, ' -H "Authorization: Bearer $EXTRACTAI_API_KEY"' if key else "", page)


def serve(a: argparse.Namespace) -> int:
    from . import packs, runtime
    if runtime.engine_missing():
        raise SetupError("extractAI is not set up on this computer yet", "Run: extractai setup")
    import logging

    import uvicorn

    from . import service
    from .page_types import resolve_many
    cfg = config.load()
    host, port = a.host or cfg["host"], a.port or cfg["port"]
    want = resolve_many(a.types or os.environ.get("EXTRACTAI_TYPES", "")) if (a.types or os.environ.get("EXTRACTAI_TYPES")) else []
    if not want and not packs.installed():
        raise SetupError("no model is installed yet", "Run: extractai setup, or: extractai serve --types product")
    _check_port(host, port)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    local = host in service.LOCAL
    key = os.environ.get("EXTRACTAI_API_KEY")
    base = "http://127.0.0.1:%d" % port if local or host == "0.0.0.0" else "http://%s:%d" % (host, port)
    print("\nextractAI answers at %s\n\n  %s\n\n  Try it in a browser: %s/docs\n  Pages are opened %s.\n  Ctrl+C stops it.\n"
          % (base, _example(base, bool(key), os.name == "nt"), base,
             "with Scrape.do" if config.token() and cfg["fetch"] != "direct" else "from this computer"), file=sys.stderr)
    if not local and not key:
        print(tui.paint("Anyone who can reach port %d can use this service and your Scrape.do credits.\n"
                        "Set EXTRACTAI_API_KEY to ask callers for a key.\n" % port, "yellow", stream=sys.stderr), file=sys.stderr)
    app = service.create(want, key, local, a.allow_private)
    uvicorn.run(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=5)
    return 0


# ---------------------------------------------------------------- models, token, doctor, update

def models(a: argparse.Namespace) -> int:
    from . import packs
    from .page_types import BY_NAME, TYPES, resolve_many
    if a.action == "list":
        for t in TYPES:
            state = tui.paint("installed", "green") if packs.is_installed(t.name) else "%d MB" % packs.size_mb(t.name) if packs.size_mb(t.name) >= 1 else "small"
            print("  %-12s %-46s %s" % (t.name, tui.cut(t.reads, 46), state))
        print("  %-12s %-46s %s" % ("detector", "tells the page types apart", tui.paint("installed", "green") if packs.is_installed(ROUTER) else "%d MB" % packs.size_mb(ROUTER)))
        print("\nAdd one with: extractai models add job")
        return 0
    asked = [ROUTER if n in ("detector", "router") else n for n in " ".join(a.names).replace(",", " ").split()]
    names = [n for n in asked if n == ROUTER] + resolve_many(" ".join(n for n in asked if n != ROUTER))
    if not names:
        raise SetupError("which one? For example: extractai models %s job" % a.action)
    if a.action == "remove":
        for name in names:
            print("%s removed, %d MB freed" % (packs.label(name), packs.remove(name)))
    else:
        want = names if ROUTER in names else packs.with_router(sorted(set(names) | set(packs.installed()), key=lambda n: list(BY_NAME).index(n)))
        bar = tui.Progress()
        for name in packs.missing(want):
            try:
                packs.install(name, bar)
            finally:
                bar.close()
            tui.done("%s model" % packs.label(name))
        print("Installed: %s" % ", ".join(packs.installed()))
        if _running(config.load()):
            print("Restart extractai serve to load the new models at the start.")
    config.save(types=packs.installed())
    return 0


def token(a: argparse.Namespace) -> int:
    from . import fetch, wizard
    if a.remove:
        config.save_token(None)
        print("The token is removed. Pages are opened from this computer again.")
        return 0
    if a.stdin:
        value = sys.stdin.readline().strip()
        if not value:
            raise SetupError("no token arrived on standard input")
        fetch.account(value)
        config.save_token(value)
        config.save(fetch="auto")
        tui.done("token works and is saved")
        return 0
    if not sys.stdin.isatty():
        raise SetupError("this is not a terminal to type a token in", "Use: extractai token --stdin, or set SCRAPE_DO_TOKEN")
    print("Free token, no card: " + wizard.SIGN_UP)
    if wizard.ask_token():
        config.save(fetch="auto")
        return 0
    return 1


def doctor(_: argparse.Namespace) -> int:
    """Check everything a page has to pass through, and say how to fix what is wrong."""
    import shutil

    from . import fetch, packs, runtime
    bad = 0

    def report(ok: Optional[bool], text: str, hint: str = "") -> None:
        nonlocal bad
        bad += ok is False
        mark = tui.paint("  ok ", "green") if ok else tui.paint("  !! ", "red") if ok is False else "   . "
        print("%s %s%s" % (mark, text, "\n      " + hint if hint else ""))
    about = runtime.describe()
    report(True, "extractAI %s, Python %s, %s, %s GB memory" % (__version__, about["python"], about["system"], about["memory_gb"]))
    report(None, "folder: %s" % config.home())
    gone = runtime.engine_missing()
    report(not gone, "engine %s" % ("is missing: " + ", ".join(gone) if gone else "installed (PyTorch for %s)" % runtime.torch_build()),
           "Run: extractai setup" if gone else "")
    gpu = runtime.nvidia()
    if gpu:
        report(None if gpu.usable else False, "%s, driver %s" % (gpu.name, gpu.driver),
               "" if gpu.usable else "Driver %d or newer is needed to use it." % runtime.CUDA_DRIVER)
    have = packs.installed()
    report(bool(have), "models: %s" % (", ".join(have) or "none"), "" if have else "Run: extractai setup")
    for name in have:
        try:
            fields, model = config.own(name)
        except config.SetupError as e:
            report(False, str(e))
            continue
        if fields or model:
            report(True, "your own for %s: %s" % (name, " and ".join(
                (["a model"] if model else []) + (["the field " + ", ".join(config.own_fields(name))] if fields else []))))
    if len(have) > 1:
        ok = packs.is_installed(ROUTER)
        report(ok, "page-type detector %s" % ("installed" if ok else "missing"), "" if ok else "Run: extractai models add detector")
    folder = config.home() if config.home().is_dir() else Path.home()
    report(None, "%.1f GB free on this disk" % (shutil.disk_usage(folder).free / 1e9))
    value = config.token()
    if value:
        try:
            info = fetch.account(value)
            left = info["credits_left"]
            report(True, "Scrape.do: token works, %s credits left this month" % ("{:,}".format(left) if isinstance(left, int) else "?"))
        except fetch.FetchError as e:
            report(False, "Scrape.do: " + e.message, e.hint)
    else:
        report(None, "Scrape.do: no token. Pages are opened from this computer, and many sites refuse that.", "Add one: extractai token")
    client = _running(config.load())
    report(None, "service: %s" % ("running at " + client.base_url if client else "not running. Start it with: extractai serve"),
           "It asks for a key. To use it from this terminal, set EXTRACTAI_API_KEY here too." if client and not _service(config.load()) else "")
    print("\n" + ("Everything works." if not bad else "%d thing%s to fix." % (bad, "" if bad == 1 else "s")))
    return 1 if bad else 0


def _installer(home: Path, powershell: bool) -> str:
    """The line that installs into this folder again. Only a folder of the user's own choice has to be named."""
    moved = home != Path.home() / ".extractai"
    if powershell:
        return ('$env:EXTRACTAI_HOME = "%s"; ' % home if moved else "") + "irm %s | iex" % INSTALL_PS1
    return "curl -fsSL %s | %sbash" % (INSTALL_SH, 'EXTRACTAI_HOME="%s" ' % home if moved else "")


def update(_: argparse.Namespace) -> int:
    """The installer is also the updater: it replaces the program and keeps models, settings and token."""
    if not (config.home() / "install.json").is_file():
        print("This copy was not put here by the installer. Update it the way you installed it, for example:\n\n"
              "  pip install --upgrade extractai\n  docker compose pull && docker compose up -d")
        return 0
    print("To update, run the installer again. It keeps your models, settings and token:\n\n  %s" % _installer(config.home(), os.name == "nt"))
    return 0


def mcp(_: argparse.Namespace) -> int:
    from .mcp import main as run
    return run()


def setup(a: argparse.Namespace) -> int:
    from . import wizard
    return wizard.run(a.types, a.device, a.direct, a.yes)


def uninstall(a: argparse.Namespace) -> int:
    from . import wizard
    return wizard.uninstall(a.yes)


# ---------------------------------------------------------------- the command line

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="extractai", description="Web pages in, JSON out.", epilog=EXAMPLES,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version="extractAI " + __version__)
    sub = ap.add_subparsers(dest="command", metavar="command")
    types = "auto, " + ", ".join(NAMES)

    p = sub.add_parser("setup", help="choose page types, download them, connect Scrape.do")
    p.add_argument("--types", help="page types to install, separated by commas, or all")
    p.add_argument("--device", choices=("cpu", "cuda", "mps"), help="cpu, an NVIDIA GPU (cuda) or an Apple GPU (mps, not tested yet)")
    p.add_argument("--direct", action="store_true", help="open pages from this computer, not with Scrape.do")
    p.add_argument("--yes", action="store_true", help="ask nothing (a token is taken from SCRAPE_DO_TOKEN)")
    p.set_defaults(run=setup)

    p = sub.add_parser("parse", help="read one page or many")
    p.add_argument("page", nargs="+", help="a web address, an .html file, a folder of them, a .txt file with one address per line, or - for HTML on standard input")
    p.add_argument("--type", default="auto", help="the page type, when you know it: " + types)
    p.add_argument("--json", action="store_true", help="print JSON (automatic when the output goes to a file or program)")
    p.add_argument("--out", metavar="FILE", help="save the answers: .csv, .json or .jsonl")
    p.add_argument("--url", help="for a saved page: the address it came from, to complete its links")
    p.add_argument("--render", action="store_true", help="Scrape.do: open the page in a real browser first")
    p.add_argument("--country", metavar="US", help="Scrape.do: open the page from this country")
    p.add_argument("--residential", action=argparse.BooleanOptionalAction, help="Scrape.do: always or never use a residential address (default: only when blocked)")
    p.add_argument("--direct", action="store_true", help="open the page from this computer, not with Scrape.do")
    p.add_argument("--details", action="store_true", help="also say where each value came from: the page's own data, the model, or both")
    p.add_argument("--workers", type=int, default=4, metavar="N", help="pages opened at the same time (default 4)")
    p.set_defaults(run=parse)

    p = sub.add_parser("serve", help="start the HTTP API")
    p.add_argument("--host", help="0.0.0.0 to be reachable from other computers (default 127.0.0.1)")
    p.add_argument("--port", type=int, help="default 8080")
    p.add_argument("--types", help="download these page types first when they are missing")
    p.add_argument("--allow-private", action="store_true", help="also open addresses inside your own network")
    p.set_defaults(run=serve)

    p = sub.add_parser("models", help="list, add or remove page types")
    p.add_argument("action", nargs="?", default="list", choices=("list", "add", "remove"))
    p.add_argument("names", nargs="*", help="page types")
    p.set_defaults(run=models)

    p = sub.add_parser("token", help="add or replace the Scrape.do token")
    p.add_argument("--stdin", action="store_true", help="read it from standard input")
    p.add_argument("--remove", action="store_true", help="delete the saved token")
    p.set_defaults(run=token)

    sub.add_parser("mcp", help="run as an MCP server, for AI agents").set_defaults(run=mcp)
    sub.add_parser("doctor", help="check the installation").set_defaults(run=doctor)
    sub.add_parser("update", help="get the newest version").set_defaults(run=update)
    p = sub.add_parser("uninstall", help="remove extractAI from this computer")
    p.add_argument("--yes", action="store_true", help="do not ask")
    p.set_defaults(run=uninstall)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = _parser()
    a = ap.parse_args(argv)
    if not a.command:
        ap.print_help()
        return 0
    from .fetch import FetchError
    config.find_certificates()
    try:
        return a.run(a)
    except (SetupError, FetchError) as e:
        tui.problem(e.message, e.hint)
        return 2
    except ValueError as e:                         # an unknown page type
        tui.problem(str(e))
        return 2
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130


def run() -> None:
    """The command. Stopped with Ctrl+C, it does not wait for pages that are still being downloaded."""
    code = main()
    if code == 130:
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    sys.exit(code)


if __name__ == "__main__":
    run()

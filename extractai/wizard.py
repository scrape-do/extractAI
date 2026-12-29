"""`extractai setup`: a few questions, then everything is downloaded and tried once.

Every question can be answered on the command line instead (--types, --device, --direct, --yes), for scripts, containers
and AI agents. Running it again keeps what is there and only adds what is missing.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import List, Optional

from . import config, fetch, packs, runtime, show, tui
from .config import SetupError
from .page_types import ROUTER, TYPES, resolve_many
from .tui import Option, paint

SIGN_UP = "https://dashboard.scrape.do/signup"
SAMPLE = Path(__file__).resolve().parent / "samples" / "product.html"


def run(types: Optional[str] = None, device: Optional[str] = None, direct: bool = False, yes: bool = False) -> int:
    ask = tui.interactive() and not yes
    if not ask and not yes:
        raise SetupError("setup asks questions, and this is not a terminal it can ask in",
                         "Answer them on the command line, for example: extractai setup --yes --types product,article")
    cfg = config.load()
    print("\n  " + paint("extractAI", "bold") + "   Web pages in, JSON out.")
    names = resolve_many(types) if types else _types(ask, cfg["types"] or packs.installed())
    device = _device(ask, device or (cfg["device"] if cfg["device"] != "auto" else None))
    how = "direct" if direct else _pages(ask)
    todo = packs.missing(packs.with_router(names))
    if not _agree(ask, todo, device):
        print("Nothing was downloaded. Go on any time with: extractai setup")
        return 1
    config.home().mkdir(parents=True, exist_ok=True)
    config.save(device=device, fetch=how)

    tui.heading("Installing")
    bar = tui.Progress()
    try:
        runtime.install_engine(device, bar)
    finally:
        bar.close()
    tui.done("engine, runs on %s" % _processor(device))
    for name in todo:
        try:
            packs.install(name, bar)
        finally:
            bar.close()
        tui.done("%s model" % packs.label(name))
    config.save(types=packs.installed())
    return _try_it(names) if "product" in packs.installed() else _finish()


def _types(ask: bool, before: List[str]) -> List[str]:
    if not ask:
        return before or ["product"]
    return tui.choose_many("Which pages do you want to read?",
                           [Option(t.name, t.title, t.reads) for t in TYPES], before or ["product"],
                           "Each one is a model of about 650 MB (Reviews is tiny). You can add more later.")


def _device(ask: bool, wanted: Optional[str]) -> str:
    gpu = runtime.nvidia()
    if wanted in ("cpu", "cuda", "mps"):
        if wanted == "cuda" and not (gpu and gpu.usable):
            raise SetupError("no NVIDIA GPU with driver %d or newer was found" % runtime.CUDA_DRIVER, "Use --device cpu")
        return wanted
    if gpu and not gpu.usable and ask:
        print(paint("\n%s found, but its driver (%s) is too old. Version %d or newer makes extractAI use it."
                    % (gpu.name, gpu.driver, runtime.CUDA_DRIVER), "dim"))
    if not (gpu and gpu.usable):
        return "cpu"
    if not ask:
        return "cuda"
    return tui.choose("Where should it run?", [
        Option("cuda", gpu.name, "faster, %.1f GB to download" % (runtime.PACKAGES_MB["cuda"] / 1000)),
        Option("cpu", "The processor", "works everywhere, %.1f GB to download" % (runtime.PACKAGES_MB["cpu"] / 1000))], "cuda")


def _pages(ask: bool) -> str:
    """How pages are opened: "auto" uses Scrape.do as soon as there is a token."""
    if not ask:
        return "auto"
    if config.token():
        tui.heading("Opening pages")
        tui.done("with Scrape.do, using the token you saved before")
        return "auto"
    way = tui.choose("How should it open web pages?", [
        Option("auto", "With Scrape.do", "also opens sites that block bots; 1,000 free credits a month"),
        Option("direct", "From this computer", "no account; many shops will refuse")], "auto")
    if way == "auto":
        print("\nFree token, no card: " + SIGN_UP)
        ask_token(skip=True)
    return way


def ask_token(skip: bool = False) -> bool:
    """Ask for the Scrape.do token until one works. Nothing is shown while it is typed or pasted."""
    while True:
        value = tui.ask_hidden("Paste your token%s: " % (", or press Enter to add it later" if skip else ""))
        if not value:
            if skip:
                print(paint("  Add it any time with: extractai token", "dim"))
            return False
        try:
            info = fetch.account(value)
        except fetch.FetchError as e:
            tui.problem(e.message, e.hint)
            continue
        config.save_token(value)
        left = info.get("credits_left")
        tui.done("token works%s" % (", {:,} credits left this month".format(left) if isinstance(left, int) else ""))
        return True


def _processor(device: str) -> str:
    gpu = runtime.nvidia() if device == "cuda" else None
    return gpu.name if gpu else {"mps": "the Apple GPU"}.get(device, "the processor")


def _agree(ask: bool, todo: List[str], device: str) -> bool:
    engine = 0 if not runtime.engine_missing() else runtime.PACKAGES_MB["cuda" if device == "cuda" else "cpu"]
    models = sum(packs.size_mb(n) for n in todo)
    print()
    if engine or todo:
        print("To download: %.1f GB (%s)" % ((engine + models) / 1000, " and ".join(
            ["the engine"] * bool(engine) + ["%d model%s" % (len(todo), "" if len(todo) == 1 else "s")] * bool(todo))))
    print("Folder:      %s" % config.home())
    if ROUTER in todo:
        print(paint("One of the models is the detector: it tells the page types apart, so you never have to.", "dim"))
    return tui.confirm("Go ahead?") if ask else True


def _try_it(names: List[str]) -> int:
    """Read a page that ships with extractAI, so the first run is not the user's first test."""
    from . import reader
    from .pool import Pool, ReadError
    tui.heading("Trying it", "A product page from a made-up shop, read on this computer. The first start is the slowest.")
    status = tui.Status()
    try:
        with Pool(on_load=lambda name, seconds: status("  Loading the %s model ..." % name)) as pool:
            answer = reader.read(pool, "https://aiwebscraping.com/samples/product/", SAMPLE.read_text(encoding="utf-8"), "product")
    except ReadError as e:
        status.clear()
        tui.problem(e.message, e.hint)
        return 1
    status.clear()
    print("\n" + "\n".join("  " + ln for ln in show.screen(answer, indent=2).splitlines()))
    return _finish()


def _finish() -> int:
    command = "extractai"
    print("""
%s

  %s parse https://...      read a page from the command line
  %s serve                  start the HTTP API on http://127.0.0.1:%d

  Guides: https://github.com/scrape-do/extractAI/tree/main/docs""" % (
        paint("extractAI is ready.", "bold"), command, command, config.load()["port"]))
    return 0


OURS = ("models", "logs", "venv", "python", "bin", "cache", "config.json", "install.json", ".env")


def _locked(home: Path) -> bool:
    """Windows does not delete a program while it runs, and this one runs from the folder it should delete."""
    return os.name == "nt" and Path(sys.prefix).resolve().is_relative_to(home.resolve())


def uninstall(yes: bool = False) -> int:
    """Delete what extractAI put into its home folder: models, settings, token and the program. Nothing else there."""
    import shutil
    home = config.home()
    program_too = (home / "install.json").is_file()         # with pip, the program is in a Python of the user's own
    ours = [home / name for name in OURS if (home / name).exists()]
    if not ours:
        print("Nothing to remove in %s." % home)
        return 0
    if not yes and not (tui.interactive() and tui.confirm("Delete extractAI, its models and settings from %s?" % home, False)):
        print("Nothing was changed.")
        return 1
    program = [p for p in ours if p.name in ("venv", "python", "bin")] if _locked(home) else []
    for path in ours:
        if path not in program:
            shutil.rmtree(path, ignore_errors=bool(program)) if path.is_dir() and not path.is_symlink() else path.unlink()
    if program:
        rest = [home] if set(home.iterdir()) <= set(ours) else program          # not a folder that also holds other things
        command = Path.home() / ".local" / "bin" / "extractai.exe"
        print('Models, settings and token are deleted. This program is still running, so paste the rest into PowerShell:\n\n'
              '  Remove-Item -Recurse -Force %s\n\n'
              'The folder .local\\bin stays on your PATH: other programs use it too.'
              % ", ".join('"%s"' % p for p in rest + [command] * command.is_file()))
        return 0
    if not any(home.iterdir()):
        home.rmdir()
    link = Path.home() / ".local" / "bin" / "extractai"
    if link.is_symlink() and not link.exists():
        link.unlink()
    print("extractAI is removed." if program_too else "Models, settings and token are deleted. Now remove the program: pip uninstall extractai")
    for name in (".bashrc", ".zshrc", ".bash_profile", ".profile", ".config/fish/config.fish"):
        try:
            if "# extractAI\n" in (Path.home() / name).read_text(encoding="utf-8", errors="replace"):
                print("One line stays in ~/%s, under \"# extractAI\": it puts ~/.local/bin on your PATH, and other programs use that folder too." % name)
        except OSError:
            pass
    return 0

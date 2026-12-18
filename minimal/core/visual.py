"""Visual check of a parser: screenshots of sample pages, the element each field came from outlined and labelled.

Rendering uses the shared scrape-ai/ai/page_shot.py (the stored HTML, scripts off, <base href> = the page URL, so the
screenshot shows exactly what was parsed). Playwright's sync API is single-threaded, so a small pool of worker threads
each owns one Shooter (browser); render() hands a page to the pool and returns a Future.

  pick_pages(samples, n)            diverse sample URLs (different templates / field shapes)
  render(html, url, outlines)       Future -> {"tiles": [png], "boxes": {...}, "height", "error"}
  outlines_for(output)              [(field, "xpath"|"css", selector)] from the parser's `used` sources on a page
  save(shot, folder, stem)          PNG files -> paths relative to <data>/shots
PNGs live under <data dir>/shots/<key-safe>/<job tag>/.
"""
import concurrent.futures
import io
import os
import queue
import re
import threading

from . import laya, settings  # noqa: F401  (core.laya puts minimal/engine on sys.path)

SHOTS = os.path.join(settings.DATA, "shots")
_POOL = {"q": None, "threads": [], "lock": threading.Lock()}
WORKERS = int(os.environ.get("AP_SHOTS_PARALLEL", "2"))
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def key_safe(key):
    return re.sub(r"[^a-z0-9.-]+", "_", key.lower()).strip("_")[:120]


# ---------------------------------------------------------------- the render pool

def _worker(q):
    sh, err = None, None

    def start():
        nonlocal sh, err
        try:
            import page_shot
            sh = page_shot.Shooter(max_tiles=3).__enter__()
            err = None
        except Exception as e:  # no browser on this machine: every render fails with the reason
            sh, err = None, f"screenshots unavailable: {type(e).__name__}: {e}"[:300]
    start()
    while True:
        task = q.get()
        if task is None:
            break
        fut, html, url, outlines = task
        if not fut.set_running_or_notify_cancel():
            continue
        if sh is None:
            start()
        if sh is None:
            fut.set_exception(RuntimeError(err))
            continue
        try:
            res = sh.shoot(html, url, outlines=outlines or None)
            if res.get("error") and not res.get("tiles"):  # the browser may have died: start a fresh one next time
                try:
                    sh.__exit__(None, None, None)
                except Exception:
                    pass
                sh = None
            fut.set_result(res)
        except Exception as e:
            fut.set_exception(e)
            sh = None


def render(html, url, outlines=None):
    """Queue one page for a screenshot. -> concurrent.futures.Future"""
    with _POOL["lock"]:
        if _POOL["q"] is None:
            _POOL["q"] = queue.Queue()
            for i in range(max(1, WORKERS)):
                t = threading.Thread(target=_worker, args=(_POOL["q"],), daemon=True, name=f"shots-{i}")
                t.start()
                _POOL["threads"].append(t)
    fut = concurrent.futures.Future()
    _POOL["q"].put((fut, html, url, list(outlines or [])))
    return fut


# ---------------------------------------------------------------- which pages

def _empty(v):
    return v is None or v == "" or v == [] or v == {}


def features(smp):
    """Features that tell templates apart: fields Laya filled, stock state, body classes, page size."""
    f = set()
    for n, v in (smp.get("laya") or {}).items():
        if not _empty(v):
            f.add("has:" + n)
            if isinstance(v, bool):
                f.add(f"{n}:{v}")
    html = smp.get("html") or ""
    m = re.search(r"<body\b[^>]*\bclass\s*=\s*[\"']([^\"']*)", html[:400000], re.I)
    if m:
        f |= {"body:" + t for t in m.group(1).split() if not re.search(r"\d{3,}", t)}
    f.add(f"size:{min(9, len(html) // 150000)}")
    return f


def pick_pages(samples, n, exclude=()):
    """n diverse sample URLs: the richest page first, then each next one farthest (Jaccard) from those picked."""
    pool = [x for x in samples if x["url"] not in exclude and x.get("html")]
    seen, uniq = set(), []
    for x in pool:
        if x["url"] not in seen:
            seen.add(x["url"])
            uniq.append(x)
    if not uniq:
        return []
    feats = {x["url"]: features(x) for x in uniq}
    first = max(uniq, key=lambda x: (sum(1 for t in feats[x["url"]] if t.startswith("has:")), -uniq.index(x)))
    picked = [first["url"]]
    while len(picked) < min(n, len(uniq)):
        best, best_d = None, -1.0
        for x in uniq:
            u = x["url"]
            if u in picked:
                continue
            d = min(1 - len(feats[u] & feats[p]) / max(1, len(feats[u] | feats[p])) for p in picked)
            if d > best_d:
                best, best_d = u, d
        picked.append(best)
    return picked


# ---------------------------------------------------------------- outlines, files

def _image_xpath(u):
    fn = str(u).split("?")[0].rstrip("/").rsplit("/", 1)[-1]
    fn = re.sub(r"[_-](?:\d+x\d*|\d*x\d+)(?=\.)", "", fn)
    stem = fn.rsplit(".", 1)[0] if "." in fn else fn
    if len(stem) < 5 or "'" in stem:
        return None
    return f"//img[contains(@src,'{stem}') or contains(@srcset,'{stem}') or contains(@data-src,'{stem}')]"


def outlines_for(output):
    """[(field, how, selector)] for the fields served by a DOM selector on this page (plus the photo when it came from
    JSON-LD/meta: the <img> with the same file name)."""
    found = {}
    for f, lab in (output.get("used") or {}).items():
        if not lab:
            continue
        sel = None
        if f == "image" and output["data"].get("image") and (not lab.startswith(("xpath:", "css:")) or "meta" in lab):
            x = _image_xpath(output["data"]["image"])
            sel = ("xpath", x) if x else None
        elif lab.startswith("xpath:"):
            sel = ("xpath", lab[6:])
        elif lab.startswith("css:"):
            sel = ("css", lab[4:])
        if sel:
            found.setdefault(sel, []).append(f)
    # one box per element: fields read from the same element share it ("price+currency")
    return [("+".join(fs), how, s) for (how, s), fs in found.items()]


def blank(png):
    """True when a tile is (nearly) one colour: the page did not render without its scripts."""
    try:
        from PIL import Image, ImageStat
        im = Image.open(io.BytesIO(png)).convert("L").resize((96, 105))
        return ImageStat.Stat(im).stddev[0] < 6
    except Exception:
        return False


def keep_tiles(shot, boxes_needed=True):
    """The tiles worth sending: the first, plus any tile holding a visible outlined box."""
    tiles = shot.get("tiles") or []
    if not tiles:
        return []
    keep = {0}
    th = 1400  # Shooter tile height in page px
    for b in (shot.get("boxes") or {}).values():
        if b.get("found") and b.get("visible"):
            keep.add(min(len(tiles) - 1, max(0, int(b["y"] // th))))
    return [tiles[i] for i in sorted(keep)][:3] if boxes_needed else tiles[:1]


def image_blocks(tiles):
    """Messages API image blocks for PNG tiles (page_shot.image_blocks)."""
    import page_shot
    return page_shot.image_blocks(tiles)


def save(tiles, folder, stem):
    """Write PNG tiles; -> paths relative to <data>/shots (forward slashes), absolute when the folder is on another
    drive than <data>/shots (the original raised ValueError there)."""
    os.makedirs(folder, exist_ok=True)
    out = []
    for i, png in enumerate(tiles):
        p = os.path.join(folder, f"{stem}-t{i + 1}.png")
        with open(p, "wb") as f:
            f.write(png)
        try:
            out.append(os.path.relpath(p, SHOTS).replace(os.sep, "/"))
        except ValueError:  # Windows: the folder is on another drive than <data>/shots (no relative path exists)
            out.append(os.path.abspath(p).replace(os.sep, "/"))
    return out

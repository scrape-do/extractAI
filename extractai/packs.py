"""The models on disk: which are installed, download one, remove one.

Each model is one zip on the GitHub release (addons/manifest.json lists address, size and sha256). A download resumes
where it stopped, is checked against its sha256 before anything is unpacked, and the zip is deleted afterwards.

EXTRACTAI_PACKS points to a folder or web address that holds the same zips: a mirror, or a machine without internet.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional

from . import config
from .config import SetupError
from .page_types import BY_NAME, NAMES, ROUTER

Progress = Callable[[str, int, int], None]      # (what, done bytes, total bytes)
CHUNK = 1 << 20
STALLED = 20                # seconds without a byte before a download connects again
MOVED = 5 << 20             # a try that brought this much counts as progress
SPARE = 300 * 1024 ** 2                         # never fill the disk to the last byte


def _serving() -> Dict:
    return json.loads((config.app_root() / "models" / "serving.json").read_text(encoding="utf-8"))["models"]


def _manifest() -> Dict:
    return json.loads((config.app_root() / "addons" / "manifest.json").read_text(encoding="utf-8"))["packs"]


def model_id(name: str) -> str:
    """The id in models/serving.json for a short name (or for the router)."""
    return ROUTER if name == ROUTER else BY_NAME[name].model


def _pack(name: str) -> Dict:
    return _manifest()[_serving()[model_id(name)]["pack"]]


def label(name: str) -> str:
    """What people read: the router is the one that tells page types apart."""
    return "detector" if name == ROUTER else name


def folder(name: str) -> Path:
    return config.models_dir().joinpath(*_serving()[model_id(name)]["folder"].split("/"))


def size_mb(name: str) -> float:
    return _pack(name)["zip_mb"]


def is_installed(name: str) -> bool:
    """The model folder with every file its SHA256SUMS names (a half-finished copy does not count)."""
    where = folder(name)
    try:
        lines = (where / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    files = [ln.split(None, 1)[1].strip().lstrip("*") for ln in lines if len(ln.split(None, 1)) == 2]
    return bool(files) and all((where / f).is_file() for f in files)


def installed() -> List[str]:
    return [n for n in NAMES if is_installed(n)]


def with_router(names: Iterable[str]) -> List[str]:
    """What to download for these page types: with more than one, the detector that tells them apart too."""
    names = list(names)
    return names + [ROUTER] if len(names) > 1 else names


def missing(names: Iterable[str]) -> List[str]:
    return [n for n in names if not is_installed(n)]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _check_space(where: Path, need: int, what: str) -> None:
    free = shutil.disk_usage(where).free
    if free < need + SPARE:
        raise SetupError("not enough disk space for %s: %.1f GB needed, %.1f GB free in %s"
                         % (what, (need + SPARE) / 1e9, free / 1e9, where),
                         "Free some space, or move the models: set EXTRACTAI_HOME to a folder on another disk.")


def _download(url: str, dest: Path, about: int, label: str, progress: Optional[Progress]) -> None:
    """Fetch url into dest, continuing a partial file. Gives up after five tries in a row that brought nothing, so a
    line that keeps breaking still gets there. `about` is only for the bar: whether the file is complete is decided by
    the length the server states."""
    failed = 0
    while True:
        have = start = dest.stat().st_size if dest.exists() else 0
        request = urllib.request.Request(url, headers={"User-Agent": "extractAI", "Accept": "application/octet-stream"})
        if have:
            request.add_header("Range", "bytes=%d-" % have)
        try:
            with urllib.request.urlopen(request, timeout=STALLED) as response:
                if have and response.status != 206:     # the server ignored the range: start over
                    have = start = 0
                length = int(response.headers.get("Content-Length") or 0)
                total = have + length if length else 0
                with open(dest, "ab" if have else "wb") as out:
                    while True:
                        chunk = response.read(CHUNK)
                        if not chunk:
                            break
                        out.write(chunk)
                        have += len(chunk)
                        if progress:
                            progress(label, have, total or about)
            if have >= total:
                return
            reason = "the connection closed early"
        except urllib.error.HTTPError as e:
            if e.code == 416:                           # nothing left to fetch: the partial file was complete
                return
            if e.code in (401, 403, 404):
                raise SetupError("%s could not be downloaded: %s answered %d" % (label, url, e.code),
                                 "Check your connection or proxy and try again.") from None
            reason = "HTTP %d" % e.code
        except (http.client.HTTPException, urllib.error.URLError, OSError) as e:
            reason = str(getattr(e, "reason", e)) or type(e).__name__
        failed = 1 if have - start >= MOVED else failed + 1
        if failed >= 5:
            raise SetupError("%s could not be downloaded: %s" % (label, reason),
                             "Run the same command again: the download continues where it stopped.")
        if progress:
            progress(label + " (connection lost, trying again)", 0, 0)
        time.sleep(2 * failed)


def install(name: str, progress: Optional[Progress] = None) -> None:
    """Download, check and unpack one model. Safe to run again."""
    if is_installed(name):
        return
    pack = _pack(name)
    root = config.models_dir()
    work = root / ".downloads"
    work.mkdir(parents=True, exist_ok=True)
    zipped, unpacked = int(pack["zip_mb"] * 1e6), int(pack["unpacked_mb"] * 1e6)
    source = os.environ.get("EXTRACTAI_PACKS", "").strip()
    part, delete = work / (pack["file"] + ".part"), True
    if source and not source.startswith(("http://", "https://")):
        part, delete = Path(source).expanduser() / pack["file"], False
        if not part.is_file():
            raise SetupError("%s is not in %s" % (pack["file"], source))
        _check_space(root, unpacked, "the %s model" % label(name))
    else:
        have = part.stat().st_size if part.exists() else 0
        _check_space(root, max(0, zipped - have) + unpacked, "the %s model" % label(name))
        _download("%s/%s" % (source.rstrip("/"), pack["file"]) if source else pack["url"], part, zipped, label(name), progress)
    if progress:
        progress(label(name) + " (checking)", 0, 0)
    if _sha256(part) != pack["sha256"]:
        if delete:
            part.unlink()
        raise SetupError("the %s download is damaged: its checksum does not match" % label(name),
                         "Run the same command again to download a fresh copy.")
    _unpack(part, name, root)
    if delete:
        part.unlink()


def _unpack(zip_path: Path, name: str, root: Path) -> None:
    final = folder(name)
    prefix = "models/%s/" % final.relative_to(root).as_posix()
    staging = root / ".downloads" / (name + ".unpacked")
    shutil.rmtree(staging, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            rel = info.filename[len(prefix):]
            if not info.filename.startswith(prefix) or ".." in rel.split("/"):
                raise SetupError("%s holds an unexpected file: %s" % (zip_path.name, info.filename))
            dest = staging.joinpath(*rel.split("/"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out, CHUNK)
    shutil.rmtree(final, ignore_errors=True)
    final.parent.mkdir(parents=True, exist_ok=True)
    os.replace(staging, final)


def remove(name: str) -> float:
    """Delete one model. -> megabytes freed."""
    where = folder(name)
    freed = sum(f.stat().st_size for f in where.rglob("*") if f.is_file()) / 1e6 if where.is_dir() else 0.0
    shutil.rmtree(where, ignore_errors=True)
    return freed

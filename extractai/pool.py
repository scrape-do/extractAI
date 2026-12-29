"""The running models: starts a process per model when it is first needed, and keeps as many as the memory allows.

    pool = Pool()
    pool.read(html, url)                 # detects the page type, then reads the page
    pool.read(html, url, "product")

This is what lets the command line and the HTTP service answer every page type at one address.
"""
from __future__ import annotations

import contextlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Callable, ContextManager, Dict, List, Optional

from . import config, packs, runtime
from .page_types import AUTO, ROUTER, from_router, resolve

LOAD_TIMEOUT = 600          # a first start on a slow disk can take minutes
WORKER = [sys.executable, "-m", "extractai.worker"]


class ReadError(Exception):
    """`code` is stable (for programs), the message and the hint are for people."""

    def __init__(self, code: str, message: str, hint: str = ""):
        super().__init__(message)
        self.code, self.message, self.hint = code, message, hint


def _short(text: Any) -> str:
    """The first line of an error, cut to a readable length. PyTorch's own can fill pages; the log keeps all of it."""
    lines = [ln.strip() for ln in str(text).splitlines() if ln.strip()]
    line = " ".join(lines[:2]) if lines and lines[0].endswith(":") else (lines or ["no reason given"])[0]
    return line if len(line) <= 300 else line[:297] + "..."


class Worker:
    """One model process. One page at a time; callers wait their turn."""

    def __init__(self, name: str, device: str, threads: int):
        self.name = name
        self.lock = threading.Lock()
        self.used = time.time()
        self.waiting = 0
        self.device: Optional[str] = None
        self.load_seconds: Optional[float] = None
        logs = config.home() / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        self.log = logs / (name + ".log")
        env = {"SPEED": "1", **os.environ,          # the engine's faster mode on a processor, with the same values
               "PYTHONUTF8": "1", "PYTHONHASHSEED": "0",      # the same page gives the same answer after every start
               "TOKENIZERS_PARALLELISM": "false", "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
        env.pop(config.TOKEN, None)                 # the models have no use for the token
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(
                [*WORKER, packs.model_id(name), device, str(threads or 0)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
        self.answers: "queue.Queue[Optional[Dict[str, Any]]]" = queue.Queue()
        threading.Thread(target=self._listen, daemon=True, name="extractai-" + name).start()

    def _listen(self) -> None:
        for line in self.process.stdout:            # type: ignore[union-attr]
            try:
                self.answers.put(json.loads(line))
            except ValueError:
                continue
        self.answers.put(None)                      # the process is gone
        self.process.stdout.close()                 # type: ignore[union-attr]

    def _next(self, timeout: float) -> Dict[str, Any]:
        try:
            answer = self.answers.get(timeout=timeout)
        except queue.Empty:
            self.stop()
            raise ReadError("timeout", "the %s model took longer than %d seconds" % (packs.label(self.name), timeout)) from None
        if answer is None:
            self.answers.put(None)                  # the next caller must hear it too
            code = self.process.wait()
            low = code in (-9, 137, 3221225495)     # killed for memory: Linux, a container, Windows
            raise ReadError("model_stopped", "the %s model stopped (exit code %s)" % (packs.label(self.name), code),
                            "This is usually a lack of memory. Close other programs or set EXTRACTAI_MAX_LOADED=1. "
                            "Log: %s" % self.log if low else "Log: %s" % self.log)
        return answer

    def wait_ready(self) -> None:
        answer = self._next(LOAD_TIMEOUT)
        if not answer.get("ready"):
            raise ReadError("model_failed", "the %s model did not start: %s" % (packs.label(self.name), _short(answer.get("error"))),
                            "Log: %s" % self.log)
        self.device, self.load_seconds = answer.get("device"), answer.get("seconds")

    def ask(self, op: str, html: str, url: str, timeout: float) -> Dict[str, Any]:
        """Call with the lock held."""
        self.used = time.time()
        line = json.dumps({"op": op, "html": html, "url": url}).encode("ascii") + b"\n"
        try:
            self.process.stdin.write(line)          # type: ignore[union-attr]
            self.process.stdin.flush()              # type: ignore[union-attr]
        except OSError:
            pass                                    # _next() explains why the process is gone
        answer = self._next(timeout)
        self.used = time.time()
        if not answer.get("ok"):
            raise ReadError("read_failed", "the %s model could not read this page: %s" % (packs.label(self.name), _short(answer.get("error"))),
                            "Log: %s" % self.log)
        return answer

    def alive(self) -> bool:
        return self.process.poll() is None

    def stop(self) -> None:
        try:
            self.process.stdin.close()              # type: ignore[union-attr]
        except OSError:
            pass
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


class Pool:
    def __init__(self, device: Optional[str] = None, max_loaded: Optional[int] = None,
                 on_load: Optional[Callable[[str, Optional[float]], None]] = None):
        cfg = config.load()
        self.device = device or cfg["device"] or "auto"
        self.threads = cfg["threads"] or runtime.cpu_limit()
        self.timeout = cfg["timeout"]
        gpu = self.device in ("cuda", "auto") and runtime.torch_build() == "cuda"
        self.max_loaded = max(1, max_loaded or cfg["max_loaded"] or runtime.models_that_fit("cuda" if gpu else "cpu"))
        self.on_load = on_load or (lambda name, seconds: None)
        self._workers: Dict[str, Worker] = {}
        self._closed = False
        self._free = threading.Condition()          # guards _workers and the `waiting` counts
        self._processor = threading.Lock()          # see _turn

    # -- reading

    def read(self, html: str, url: str, page_type: str = AUTO) -> Dict[str, Any]:
        """{"type", "data", "confidence", "source", "meta": {...}}. A page that is none of the types has type None."""
        name, meta = resolve(page_type), {}
        if name == AUTO:
            name, meta = self._detect(html, url)
            if name is None:
                return {"type": None, "data": {}, "confidence": {}, "source": {}, "meta": meta}
        if not packs.is_installed(name):
            hint = "Add it with: extractai models add %s" % name
            if not meta:
                raise ReadError("model_not_installed", "the %s model is not installed" % name, hint)
            sure = meta.get("type_confidence")
            raise ReadError("model_not_installed", "this looks like %s %s page%s, and the %s model is not installed" % (
                "an" if name[0] in "aeiou" else "a", name, " (%d%% sure)" % round(sure * 100) if sure else "", name),
                hint + ". If the page is something else, name its type.")
        answer = self._ask(name, "parse", html, url)
        meta["read_ms"] = answer["ms"]
        return {"type": name, **answer["result"], "meta": meta}

    def _detect(self, html: str, url: str):
        have = packs.installed()
        if not have:
            raise ReadError("model_not_installed", "no model is installed yet", "Run: extractai setup")
        if not packs.is_installed(ROUTER):
            if len(have) == 1:
                return have[0], {"type_from": "the only installed model"}
            raise ReadError("model_not_installed", "the page-type detector is not installed",
                            "Say which type the page is, or run: extractai models add detector")
        answer = self._ask(ROUTER, "route", html, url)
        name, confidence = from_router(answer["result"]["class"]), answer["result"]["confidence"]
        return name, {"type_confidence": round(confidence, 3) if confidence is not None else None,
                      "detect_ms": answer["ms"]}

    # -- processes

    def _turn(self, worker: Worker) -> ContextManager[Any]:
        """On a processor one page is read at a time: a single read already uses every core, and three at once took
        three times as long as one after the other. A GPU reads several pages at once."""
        return self._processor if worker.device == "cpu" and worker.name != "reviews" else contextlib.nullcontext()

    def _ask(self, name: str, op: str, html: str, url: str) -> Dict[str, Any]:
        worker = self._borrow(name)
        try:
            with worker.lock, self._turn(worker):
                return worker.ask(op, html, url, self.timeout)
        except ReadError:
            if not worker.alive():
                with self._free:
                    if self._workers.get(name) is worker:
                        del self._workers[name]
                worker.stop()
            raise
        finally:
            with self._free:
                worker.waiting -= 1
                self._free.notify_all()

    def _borrow(self, name: str) -> Worker:
        """A loaded worker for this model, with the caller counted in. Starts it when needed, and to make room stops
        the one that was idle longest."""
        with self._free:
            while True:
                if self._closed:
                    raise ReadError("busy", "extractAI is stopping")
                worker = self._workers.get(name)
                if worker and worker.alive():
                    worker.waiting += 1
                    return worker                   # still loading? then its lock is held until it is ready
                if worker:
                    del self._workers[name]
                if len(self._workers) < self.max_loaded:
                    break
                idle = [w for w in self._workers.values() if w.waiting == 0]
                if idle:
                    oldest = min(idle, key=lambda w: w.used)
                    del self._workers[oldest.name]
                    oldest.stop()
                elif not self._free.wait(timeout=self.timeout):
                    raise ReadError("busy", "every loaded model is busy", "Try again in a moment.")
            worker = Worker(name, self.device, self.threads)
            worker.waiting = 1
            worker.lock.acquire()                   # nobody asks before it is ready
            self._workers[name] = worker
        self.on_load(packs.label(name), None)
        try:
            worker.wait_ready()
        except ReadError:
            with self._free:
                worker.waiting -= 1
                if self._workers.get(name) is worker:
                    del self._workers[name]
                self._free.notify_all()
            worker.stop()
            raise
        finally:
            worker.lock.release()
        self.on_load(packs.label(name), worker.load_seconds)
        return worker

    def preload(self, names: List[str]) -> None:
        """Load these models now, as many as fit, so the first page does not wait."""
        for name in names[:self.max_loaded]:
            with self._processor:                   # a page that is being read goes first, loading would slow it down
                pass
            worker = self._borrow(name)
            with worker.lock:
                pass
            with self._free:
                worker.waiting -= 1
                self._free.notify_all()

    def loaded(self) -> List[str]:
        with self._free:
            return [packs.label(w.name) for w in self._workers.values() if w.alive() and w.device]

    def device_in_use(self) -> Optional[str]:
        with self._free:
            return next((w.device for w in self._workers.values() if w.device and w.name != "reviews"), None)

    def close(self, now: bool = False) -> None:
        """now: without waiting for the pages that are being read."""
        with self._free:
            self._closed = True
            workers, self._workers = list(self._workers.values()), {}
        for w in workers:
            if now:
                w.process.kill()
            w.stop()

    def __enter__(self) -> "Pool":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


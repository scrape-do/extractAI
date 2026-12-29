"""One model in one process. Started by pool.py; not something to run by hand.

The engine reads its settings once, when it is imported, and every model needs different ones. So each model gets its
own process, and this file is that process: it loads the model, then answers one question per line.

    stdin   {"op": "parse", "html": "...", "url": "..."}
    stdout  {"ok": true, "ms": 812, "result": {...}}  or  {"ok": false, "error": "..."}

The first line on stdout says {"ready": true, ...} once the model is loaded. Everything the libraries print goes to
stderr, which pool.py writes to a log file.
"""
from __future__ import annotations

import json
import os
import re
import signal
import sys
import time
from typing import Any, Dict


# Characters no HTML page should hold, and lxml refuses a page over: control characters, as they are or as &#1;
NOT_TEXT = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
                      r"|&#(?:x0*(?:[0-8bcef]|1[0-9a-f])|0*(?:[0-8]|1[124-9]|2\d|3[01]));", re.I)


def clean(html: str) -> str:
    return NOT_TEXT.sub("", html)


class Model:
    """The four kinds of model behind one parse()."""

    def __init__(self, model_id: str, device: str, threads: int):
        from . import config
        from .page_types import TYPES
        sys.path.insert(0, str(config.app_root() / "scripts"))
        import serve
        self.serve, self.id = serve, model_id
        cfg = serve.config()
        entry = serve.model_entry(cfg, model_id)
        self.kind = entry["kind"]
        root = str(config.models_dir())
        own, weights = config.own(next((t.name for t in TYPES if t.model == model_id), model_id))
        if (own or weights) and self.kind != "fields":
            raise RuntimeError("own fields and models work for pages about one thing, not for lists and reviews")
        self.page_type = serve.apply(model_id, models=root, weights=weights, device="cpu" if device == "cpu" else None)
        if own:                                 # read by the engine when it is imported
            os.environ["OWN_FIELDS"] = json.dumps({**own, "page_type": self.page_type})
        if self.kind == "reviews":              # rules and two small rankers: no PyTorch
            import reviews
            self.reviews, self.device = reviews, "cpu"
            return
        import torch
        if threads:
            torch.set_num_threads(threads)
        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("PyTorch does not see an NVIDIA GPU on this machine")
        self.device = "mps" if device == "mps" else "cuda" if torch.cuda.is_available() else "cpu"
        import laya
        load = laya.load                        # the engine never names a device; Laya would pick an Apple GPU by itself
        laya.load = lambda path, device=self.device, **more: load(path, device=device, **more)
        if self.kind == "list":
            import lserve
            self.lserve = lserve
            self.lists = lserve.ListingModel(serve.weights_dir(cfg, model_id, root)).load(device=self.device)
            if getattr(self.lists, "laya_error", None):
                raise RuntimeError(str(self.lists.laya_error))
            return
        import engine
        self.engine = engine
        if self.kind == "router":
            engine.load_page_router()
        else:
            engine.preload_specialists()

    def parse(self, html: str, url: str) -> Dict[str, Any]:
        if self.kind == "fields":
            out = self.engine.parse(html, url, memory={"site_type": self.page_type})
            return {"data": out["data"], "confidence": self.serve.confidences(out["data"], out["source"]),
                    "source": out["source"]}
        if self.kind == "reviews":
            out = self.reviews.read_reviews(html, url, mode="served")
            return {"data": {"reviews": out["reviews"]}, "confidence": {}, "source": {"reviews": out["source"]}}
        # confidence=False leaves out a second reading of the page that only grades the first; the items are the same
        result = self.lserve.contract(self.lists.parse(html, url, "generic", engine="rules+laya", confidence=False))
        main = next((ls for ls in result["lists"] if ls["role"] == "main"), {"items": []})
        items = [{"position": it["position"], **it["fields"], "sponsored": it["type"] == "sponsored"} for it in main["items"]]
        sure = [it["confidence"] for it in main["items"] if it["confidence"] is not None]
        return {"data": {"items": items}, "confidence": {"items": sum(sure) / len(sure)} if sure else {},
                "source": {"items": "model"} if items else {}}

    def route(self, html: str, url: str) -> Dict[str, Any]:
        page_class, confidence = self.engine.router_page_type(html, url)
        return {"class": page_class, "confidence": confidence}


def main() -> int:
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(2, 1)                               # from here on, a print() anywhere lands in the log
    sys.stdout = sys.stderr
    signal.signal(signal.SIGINT, signal.SIG_IGN)        # Ctrl+C is for the parent, which closes stdin

    def send(message: Dict[str, Any]) -> None:
        out.write(json.dumps(message, ensure_ascii=True, default=str) + "\n")
        out.flush()

    model_id, device, threads = sys.argv[1], sys.argv[2], int(sys.argv[3])
    started = time.time()
    try:
        model = Model(model_id, device, threads)
    except BaseException as e:                  # noqa: BLE001 (the parent must hear about every failure)
        import traceback
        traceback.print_exc()
        send({"ready": False, "error": "%s: %s" % (type(e).__name__, e)})
        return 1
    send({"ready": True, "device": model.device, "seconds": round(time.time() - started, 1)})
    for line in sys.stdin.buffer:
        started = time.time()
        try:
            ask = json.loads(line)
            result = getattr(model, {"parse": "parse", "route": "route"}[ask["op"]])(clean(ask["html"]), ask["url"])
            send({"ok": True, "ms": int((time.time() - started) * 1000), "result": result})
        except Exception as e:                  # noqa: BLE001 (one bad page never stops the model)
            import traceback
            traceback.print_exc()
            send({"ok": False, "error": ("%s: %s" % (type(e).__name__, e))[:500]})
    return 0


if __name__ == "__main__":
    code = main()
    sys.stderr.flush()
    os._exit(code)                              # nothing to save, and PyTorch takes over a second to leave by itself

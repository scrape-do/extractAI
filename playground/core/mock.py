"""Mock mode: plays a fixture run (3 sites, 42 requests, parsers written, K moving, one repair) at its pace, and
answers /pg/parse from the fixture's parse samples. No model, no key, no network: anyone can record the playground.

Two fixtures (core/uis.fixture_pref: env PG_FIXTURE, else the default UI's ui.json "fixture", else generic):
  generic  fixtures/run_generic.jsonl + parse_samples_generic.json: three made-up shops (fixtures/make_generic.py)
  real     fixtures/run_demo.jsonl + parse_samples.json: the run assembled from stored pages of three real shops
           (fixtures/build_fixtures.py); not in the public copy, where generic is always used
"""
import glob
import json
import os
import threading
import time
import urllib.parse

from . import state, uis

FIX = os.path.join(state.HERE, "fixtures")
FILES = {"generic": ("run_generic.jsonl", "parse_samples_generic.json"),
         "real": ("run_demo.jsonl", "parse_samples.json")}


def fixture_files():
    """(run file, parse samples file) of the fixture in use; falls back to whichever exists."""
    pref = uis.fixture_pref()
    for kind in (pref,) + tuple(k for k in FILES if k != pref):
        run, samples = (os.path.join(FIX, n) for n in FILES[kind])
        if os.path.isfile(run) and os.path.isfile(samples):
            return run, samples
    runs = sorted(glob.glob(os.path.join(FIX, "run_*.jsonl")))
    return (runs[0] if runs else None), os.path.join(FIX, "parse_samples.json")


def fixture_runs():
    run, _ = fixture_files()
    return [run] if run else []


def load_run(path=None):
    path = path or fixture_runs()[0]
    with open(path, encoding="utf-8") as f:
        evs = [json.loads(line) for line in f if line.strip()]
    # The real shops' screenshots are not in the repo (playground/.gitignore): a checkout without them plays the run
    # without its screenshot events instead of showing broken images.
    return [e for e in evs if e.get("type") != "shot.ready" or _shot_here((e.get("data") or {}).get("url"))]


def _shot_here(url):
    pre = "/pg/shots/demo/"
    if not url or not url.startswith(pre):
        return True
    return os.path.isfile(os.path.join(FIX, "shots", url[len(pre):]))


def parse_samples():
    with open(fixture_files()[1], encoding="utf-8") as f:
        return json.load(f)


class Player:
    """One replay at a time; stop() ends it between two events."""

    def __init__(self):
        self.thread = None
        self.stop_flag = threading.Event()
        self.run_id = None
        self.n = 0

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, run_id, speed=1.0, loop=False, path=None):
        if self.running:
            self.stop()
        events = load_run(path)
        self.stop_flag = threading.Event()
        self.run_id = run_id
        self.thread = threading.Thread(target=self._play, args=(events, run_id, speed, loop), daemon=True,
                                       name="replay")
        self.thread.start()
        return sum(1 for e in events if e["type"] == "request.start")

    def stop(self):
        self.stop_flag.set()
        if self.thread:
            self.thread.join(timeout=3)
        return True

    def _play(self, events, run_id, speed, loop):
        while True:
            t0 = time.time()
            for e in events:
                due = t0 + e["t"] / max(0.1, speed)
                while not self.stop_flag.is_set():
                    wait = due - time.time()
                    if wait <= 0:
                        break
                    self.stop_flag.wait(min(wait, 0.25))
                if self.stop_flag.is_set():
                    state.BUS.emit("run.stopped", {"by": "user"}, run_id=run_id)
                    return
                rid = e.get("request_id")
                data = dict(e.get("data") or {})
                state.BUS.emit(e["type"], data, run_id=run_id, request_id=f"{run_id}:{rid}" if rid else None,
                               key=e.get("key"))
            if not loop or self.stop_flag.is_set():
                return
            state.BUS.emit("run.reset", {"why": "replay loops"}, run_id=run_id)


PLAYER = Player()


def parse(url, page_type="auto", router_on=True, enabled=None):
    """A recorded parse: the sample with this URL, else one of the same host, else of the same page type, else the
    first. Shaped exactly as the live /pg/parse answer."""
    samples = parse_samples()
    host = (urllib.parse.urlsplit(url or "").hostname or "").removeprefix("www.")
    pick = next((s for s in samples if s["url"] == url), None)
    if pick is None and host:
        pick = next((s for s in samples if (urllib.parse.urlsplit(s["url"]).hostname or "").removeprefix("www.") == host),
                    None)
    if pick is None and page_type not in (None, "auto"):
        pick = next((s for s in samples if s["page_type"] == page_type), None)
    pick = dict(pick or samples[0])
    use_router = page_type in (None, "auto") and router_on
    if not use_router:
        r = pick["router"]
        pick["router"] = {"used": False, "pick": None, "confidence": None, "scores": {},
                          "note": "router off: the page type you chose is used" if router_on is False or page_type not in
                          (None, "auto") else None, "recorded_scores": r.get("scores")}
        if page_type not in (None, "auto"):
            pick["page_type"] = page_type
    pick["request_id"] = f"mock-{int(time.time() * 1000) % 10**9}"
    pick["mock"] = True
    pick["url_requested"] = url
    sample_file = os.path.basename(fixture_files()[1])
    pick["notes"] = [f"mock mode: an illustrative answer on a made-up shop (fixtures/{sample_file})"
                     if "generic" in sample_file else f"mock mode: a recorded answer on a stored page (fixtures/{sample_file})"]
    pick["simulated"] = True
    if enabled is not None and not enabled.get(pick["page_type"], True):
        pick["fields"] = []
        pick["route"] = "none"
        pick["notes"].append(f"model {pick['page_type']} is disabled")
    return pick

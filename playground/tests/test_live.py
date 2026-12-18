"""Live mode over minimal's real code paths with stub models (no weights, no GPU, no network): /pg/parse assembles the
router scores, fields and options; /pg/run goes through minimal's tier-2 path (key, route, stack, writer job, events);
the writer calls the configured provider (recorded answers); keys never reach a response, an event or a log."""
import hashlib
import json
import os
import time

import pytest

from conftest import DATA, SECRET

FIX = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures")
# the real shops' samples are not in the public copy: the made-up shops' samples stand in (same shape)
SAMPLES = json.load(open(os.path.join(FIX, "parse_samples.json" if os.path.isfile(os.path.join(FIX, "parse_samples.json"))
                                      else "parse_samples_generic.json"), encoding="utf-8"))
NEEDS_REAL = pytest.mark.skipif(not os.path.isfile(os.path.join(FIX, "parse_samples.json")),
                                reason="fixtures/parse_samples.json and run_demo.jsonl (real shops' pages) are not in the public copy")
PRODUCT = [s for s in SAMPLES if s["page_type"] == "ecommerce_product"]


def stored_result(url):
    s = next((x for x in PRODUCT if x["url"] == url), PRODUCT[0])
    data = {f["name"]: f["value"] for f in s["fields"]}
    conf = {f["name"]: f["confidence"] for f in s["fields"]}
    src = {f["name"]: (f"laya:{f['confidence']:.2f}" if f["confidence"] is not None else "laya") if f["value"] is not None
           else "laya:none" for f in s["fields"]}
    return {"data": data, "confidence": conf, "source": src, "locators": {}, "ms": 7, "model": "stub",
            "model_sha256": "0" * 64}


@pytest.fixture()
def live_client(fresh, monkeypatch):
    import server
    from core import live, providers
    from fastapi.testclient import TestClient
    m = live.boot()
    monkeypatch.setattr(live, "ensure", lambda mid: {"model": None})
    real_why = live.why_not_live  # served models count as installed; the ones without a pack or a live path stay so
    monkeypatch.setattr(live, "why_not_live", lambda mid: real_why(mid) if (
        mid in live.NOT_LIVE or not (live.entry(mid) or {}).get("pack")) else None)
    monkeypatch.setattr(live, "switches", lambda mid: {"globals": {}, "env": {}, "skipped": []})
    monkeypatch.setattr(live, "router_scores", lambda html, url: {
        "used": True, "pick": "ecommerce_product", "confidence": 0.97, "ms": 11, "model": "ecommerce_product",
        "scores": {"ecommerce_product": 0.97, "list_page": 0.02, "none": 0.01}})

    def fake_parse(html, url, page_type, use_markup=None):
        res = stored_result(url)
        rec = {"cands": {"title": [res["data"]["title"], "Other title"]},
               "answers": {"title": {"probabilities": {"c0": 0.9, "c1": 0.08, "none": 0.02}}}}
        live.CAP.rec = rec
        if getattr(live.CAP, "emit", None):
            live.emit_options(res, rec)
        return res
    monkeypatch.setattr(m.laya, "parse", fake_parse)
    monkeypatch.setattr(m.laya, "fields_for", lambda pt: [{"name": n} for n in PRODUCT[0]["model"] and
                                                           [f["name"] for f in PRODUCT[0]["fields"]]])
    answers = []

    def post(url, body, headers, who):  # the writer's provider: a recorded (empty) spec
        answers.append(body)
        return {"choices": [{"message": {"content": json.dumps({"fields": [], "verdicts": [], "not_product_pages": [],
                                                                "screenshot_requests": [], "notes": "stub"})},
                             "finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 10}}
    monkeypatch.setattr(providers, "_post", post)
    server.MOCK = False
    with TestClient(server.app) as c:
        c.answers = answers
        yield c
    live.stop_run()
    t0 = time.time()
    while live.running() and time.time() - t0 < 10:
        time.sleep(0.1)
    live.reset()


def test_live_health_models(live_client):
    h = live_client.get("/pg/health").json()
    assert h["ready"] is True and h["mock"] is False and "max_loaded" in h
    ms = {m["id"]: m for m in live_client.get("/pg/models").json()}
    assert len(ms) == 12 and ms["listing_page"]["state"] == "not live" and ms["router"]["weights"]


def test_live_parse_router_fields_options(live_client):
    url = PRODUCT[0]["url"]
    r = live_client.post("/pg/parse", json={"url": url, "html": "<html><h1>x</h1></html>"}).json()
    assert r["mock"] is False and r["page_type"] == "ecommerce_product" and r["router"]["pick"] == "ecommerce_product"
    title = next(f for f in r["fields"] if f["name"] == "title")
    assert title["options"][0] == {"value": title["value"], "score": 0.9}
    assert {o["value"] for o in title["options"]} >= {"Other title", None}
    assert r["timings_ms"]["router"] == 11 and r["timings_ms"]["laya"] == 7


def test_live_parse_refusals(live_client):
    live_client.post("/pg/config", json={"models": {"ecommerce_product": False}})
    r = live_client.post("/pg/parse", json={"url": "https://a.example/p", "html": "<html></html>"})
    assert r.status_code == 409 and "disabled" in r.json()["detail"]
    r = live_client.post("/pg/parse", json={"url": "https://a.example/p", "html": "<p/>", "page_type": "listing_page"})
    assert r.status_code == 501
    live_client.post("/pg/config", json={"router": {"enabled": False}, "models": {"ecommerce_product": True}})
    r = live_client.post("/pg/parse", json={"url": "https://a.example/p", "html": "<p/>"})
    assert r.status_code == 400 and "router is off" in r.json()["detail"]
    r = live_client.post("/pg/parse", json={"url": "https://a.example/p", "html": "<p/>", "page_type": "ecommerce_product"})
    assert r.status_code == 200 and r.json()["router"]["used"] is False
    live_client.post("/pg/config", json={"fetch": {"mode": "html"}})
    assert live_client.post("/pg/parse", json={"url": "https://a.example/p"}).status_code == 400


@NEEDS_REAL
def test_live_run_lifecycle_through_minimal(live_client, fresh):
    from core import live
    live_client.post("/pg/keys", json={"provider": "local", "key": SECRET})
    live_client.post("/pg/config", json={"fetch": {"mode": "replay"}, "llm": {"provider": "local"},
                                         "autoparser": {"n_learn": 3, "k_start": 2, "k_ladder": [2, 3],
                                                        "screenshots": {"enabled": False, "pages": 0}}})
    urls = [s["url"] for s in PRODUCT if "cecotec" in s["url"]][:4]
    if not all(os.path.exists(os.path.join(live.REPLAY_CACHE, hashlib.sha1(u.encode("utf-8")).hexdigest() + ".html.gz"))
               for u in urls):
        pytest.skip("replays stored pages from autoparser/data/cache, which a clean checkout does not have")
    r = live_client.post("/pg/run", json={"urls": urls, "repeat": 1})
    assert r.status_code == 200 and r.json()["requests"] == 4
    assert live_client.post("/pg/run", json={"urls": urls}).status_code == 409  # one run at a time
    t0 = time.time()
    while time.time() - t0 < 60:
        types = [e["type"] for e in fresh.BUS.recent(1000)]
        if "run.done" in types and "writer.done" in types:
            break
        time.sleep(0.2)
    evs = fresh.BUS.recent(1000)
    types = [e["type"] for e in evs]
    for t in ("run.start", "request.start", "fetch.done", "router.scores", "model.options", "model.pick", "result",
              "stack.update", "writer.start", "writer.done", "run.done"):
        assert t in types, (t, types)
    assert types.count("result") == 4
    res = [e for e in evs if e["type"] == "result"]
    assert all(e["key"] == "cecotec.es|ecommerce_product|/*" and e["data"]["route"] == "laya" for e in res)
    # auto mode: minimal picked each key (lane P's contract v1.1) and the page says how
    assert all(e["data"]["template"] == 1 and e["data"]["chosen_by"] in ("pattern", "signature", "url_hint", "router", "new")
               and e["data"]["page_type"] == "ecommerce_product" for e in res)
    rs = [e for e in evs if e["type"] == "router.scores"]
    assert len(rs) == 4 and all(e["data"].get("chosen_by") and e["data"]["page_type"] == "ecommerce_product" for e in rs)
    assert sum(1 for e in rs if e["data"]["used"]) <= 4  # the router runs only when the key needs it
    ws = next(e for e in evs if e["type"] == "writer.start")["data"]
    assert ws["provider"] == "local" and ws["samples"] == 3
    assert live_client.answers, "the writer called the configured provider"
    st = live_client.get("/pg/state").json()
    assert st["counters"]["requests"] == 4 and st["sites"][0]["n"] == 4 and st["sites"][0]["stack"] == 4
    assert live_client.post("/pg/run/stop").json()["stopped"] is False  # already done
    assert live_client.post("/pg/reset").json() == {"ok": True}
    assert not live.M.service.KEYS


def test_keys_never_leak_anywhere(live_client, fresh):
    for p in ("openai", "google", "local"):
        assert SECRET not in live_client.post("/pg/keys", json={"provider": p, "key": SECRET}).text
    texts = [live_client.get(u).text for u in ("/pg/config", "/pg/state", "/pg/health", "/pg/models",
                                               "/pg/events/recent?n=1000")]
    texts.append(live_client.post("/pg/llm/test", json={"provider": "local",
                                                        "base_url": "http://127.0.0.1:9/v1"}).text)
    fresh.BUS.emit("error", {"message": f"something with {SECRET} inside"})
    texts.append(json.dumps(fresh.BUS.recent(5)))
    assert all(SECRET not in t for t in texts)
    for root, _dirs, files in os.walk(DATA):
        for fn in files:
            if fn == "keys.json":
                continue
            with open(os.path.join(root, fn), "rb") as f:
                assert SECRET.encode() not in f.read(), os.path.join(root, fn)


def test_settings_mapping():
    from core import live, state
    c = state.get_config()
    c["autoparser"].update(n_learn=7, k_start=30, k_ladder=[10, 25, 50],
                           double_check={"enabled": True, "at_request": 5, "method": "backend"},
                           screenshots={"enabled": False, "pages": 2})
    s = live._settings_from(c)
    assert s["N_LEARN"] == 7 and s["K_START"] == 25 and s["K_LADDER"] == [10, 25, 50] and s["K_AFTER_REPAIR"] == 10
    assert s["VISUAL_CHECK"] is False and s["BACKEND_CHECK"] == "live" and s["STORE_HTML"] is False


def test_disk_guard(monkeypatch):
    from core import live
    import shutil
    from collections import namedtuple
    U = namedtuple("U", "total used free")
    monkeypatch.setattr(live, "DISK_GUARD", [("D:", 6.0)])
    monkeypatch.setattr(shutil, "disk_usage", lambda p: U(1, 1, int(0.2e9)))
    assert "models load only with 6 GB" in live.guard_reason()
    monkeypatch.setattr(shutil, "disk_usage", lambda p: U(1, 1, int(15e9)))
    assert live.guard_reason() is None


@NEEDS_REAL
def test_given_type_and_template_keys(live_client, fresh):
    """A given page type goes to minimal as it is; the double check reads the key minimal resolved, |t2 included."""
    from core import live
    assert live._template_of("a.example|ecommerce_product|/*") == 1
    assert live._template_of("a.example|ecommerce_product|/*|t2") == 2 and live._template_of(None) == 1
    m = live.boot()
    k = m.service.get_key("a.example|ecommerce_product|/*|t2")
    k.spec, k.ks.k, k.ks.n_since_check = {"fields": {}}, 5, 0
    cfg = {"autoparser": {"double_check": {"enabled": True, "at_request": 3, "method": "laya"}}}
    live._force_check(m, "a.example|ecommerce_product|/*|t2", 2, cfg)
    assert k.ks.n_since_check == 0  # not request 3 yet
    live._force_check(m, "a.example|ecommerce_product|/*|t2", 3, cfg)
    assert k.ks.n_since_check == 4  # the parser's next answer comes with Laya beside it
    m.service.KEYS.pop(k.key, None)
    live_client.post("/pg/config", json={"fetch": {"mode": "replay"}, "llm": {"provider": "local"},
                                         "autoparser": {"n_learn": 3, "k_start": 2, "k_ladder": [2, 3],
                                                        "screenshots": {"enabled": False, "pages": 0}}})
    urls = [s["url"] for s in PRODUCT if "cecotec" in s["url"]][:2]
    if not all(os.path.exists(os.path.join(live.REPLAY_CACHE, hashlib.sha1(u.encode("utf-8")).hexdigest() + ".html.gz"))
               for u in urls):
        pytest.skip("replays stored pages from autoparser/data/cache, which a clean checkout does not have")
    assert live_client.post("/pg/run", json={"urls": urls, "page_type": "ecommerce_product"}).status_code == 200
    t0 = time.time()
    while time.time() - t0 < 60 and "run.done" not in [e["type"] for e in fresh.BUS.recent(500)]:
        time.sleep(0.2)
    evs = fresh.BUS.recent(500)
    rs = [e for e in evs if e["type"] == "router.scores"]
    assert len(rs) == 2 and all(e["data"]["used"] is False and e["data"]["page_type"] == "ecommerce_product" for e in rs)
    res = [e for e in evs if e["type"] == "result"]
    assert len(res) == 2 and all(e["data"]["key"] == e["key"] == "cecotec.es|ecommerce_product|/*" for e in res)
    assert all(e["data"]["chosen_by"] in ("pattern", "signature", "new") for e in res)
    live_client.post("/pg/reset")

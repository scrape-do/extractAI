"""Mock mode: every endpoint answers, the replay plays the recorded run, the config round-trips, keys stay masked."""
import json
import os
import time

from conftest import DATA, SECRET

SHOTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures", "shots")


def test_health_models(mock_client):
    h = mock_client.get("/pg/health").json()
    assert h["ready"] is True and h["mock"] is True and h["fixtures"]
    ms = mock_client.get("/pg/models").json()
    assert len(ms) == 12
    assert {m["kind"] for m in ms} == {"page_type", "router"}
    assert all({"id", "name", "kind", "fields", "enabled", "loaded"} <= set(m) for m in ms)


def test_config_round_trip(mock_client):
    c = mock_client.get("/pg/config").json()
    assert c["autoparser"]["n_learn"] == 10 and c["llm"]["keys"] == {p: None for p in c["llm"]["keys"]}
    part = {"router": {"enabled": False}, "models": {"event": False}, "use_markup": False,
            "autoparser": {"n_learn": 5, "k_start": 10, "k_ladder": [5, 10, 25],
                           "double_check": {"enabled": True, "at_request": 12, "method": "laya"},
                           "screenshots": {"enabled": False, "pages": 2}},
            "llm": {"provider": "local", "base_url": "http://127.0.0.1:1234/v1", "models": {"local": "my-model"}}}
    c2 = mock_client.post("/pg/config", json=part).json()
    again = mock_client.get("/pg/config").json()
    assert c2 == again
    assert again["router"]["enabled"] is False and again["models"]["event"] is False
    assert again["models"]["ecommerce_product"] is True  # untouched parts keep their values
    assert again["autoparser"]["double_check"]["at_request"] == 12
    assert again["llm"]["models"]["local"] == "my-model" and again["llm"]["models"]["openai"] == "gpt-6.3-astra"
    on_disk = json.load(open(os.path.join(DATA, "config.json"), encoding="utf-8"))
    assert on_disk["autoparser"]["n_learn"] == 5
    assert mock_client.post("/pg/config", json={"reset": True}).json()["autoparser"]["n_learn"] == 10


def test_config_rejects_bad_values(mock_client):
    for bad, word in [({"autoparser": {"k_ladder": [10, 5]}}, "k_ladder"), ({"autoparser": {"n_learn": 0}}, "n_learn"),
                      ({"llm": {"provider": "acme"}}, "provider"), ({"fetch": {"mode": "ftp"}}, "fetch.mode"),
                      ({"models": {"nope": True}}, "unknown model"), ({"router": {"enabled": "yes"}}, "router"),
                      ({"llm": {"base_url": "file:///etc"}}, "base_url")]:
        r = mock_client.post("/pg/config", json=bad)
        assert r.status_code == 400 and word in r.json()["detail"], (bad, r.text)
    assert mock_client.get("/pg/config").json()["autoparser"]["n_learn"] == 10  # nothing half-applied


def test_keys_masked_and_removable(mock_client):
    r = mock_client.post("/pg/keys", json={"provider": "openai", "key": SECRET}).json()
    assert r == {"provider": "openai", "masked": "sk-t...XYZ"}
    c = mock_client.get("/pg/config")
    assert SECRET not in c.text and c.json()["llm"]["keys"]["openai"] == "sk-t...XYZ"
    # a key sent through POST /pg/config is ignored, never stored or echoed
    r2 = mock_client.post("/pg/config", json={"llm": {"keys": {"openai": "sk-other-key-000000000000"}}})
    assert "sk-other" not in r2.text and r2.json()["llm"]["keys"]["openai"] == "sk-t...XYZ"
    assert mock_client.post("/pg/keys", json={"provider": "acme", "key": "x"}).status_code == 400
    assert mock_client.post("/pg/keys", json={"provider": "google", "key": "two words"}).status_code == 400
    assert mock_client.delete("/pg/keys/openai").json() == {"provider": "openai", "masked": None}
    assert mock_client.get("/pg/config").json()["llm"]["keys"]["openai"] is None


def test_llm_test_mock_makes_no_call(mock_client):
    r = mock_client.post("/pg/llm/test", json={"provider": "openai"}).json()
    assert r["ok"] is False and r["mock"] is True and "no openai key" in r["error"]
    mock_client.post("/pg/keys", json={"provider": "openai", "key": SECRET})
    r = mock_client.post("/pg/llm/test", json={"provider": "openai"}).json()
    assert r["ok"] is True and r["model"] == "gpt-6.3-astra" and r["simulated"] is True
    assert r["note"] == "demo: no call made"
    assert mock_client.post("/pg/llm/test", json={"provider": "local"}).json()["ok"] is True
    assert mock_client.post("/pg/llm/test", json={"provider": "x"}).status_code == 400


def test_parse_mock(mock_client):
    r = mock_client.post("/pg/parse", json={"url": "https://www.lucardi.nl/anything"}).json()
    assert r["mock"] is True and r["page_type"] == "ecommerce_product" and r["route"] == "laya"
    assert r["router"]["used"] is True and abs(sum(r["router"]["scores"].values()) - 1) < 0.05
    assert {"request_id", "fields", "timings_ms"} <= set(r)
    f = r["fields"][0]
    assert {"name", "value", "confidence", "source", "options"} <= set(f)
    assert all({"value", "score"} <= set(o) for x in r["fields"] for o in x["options"])
    r2 = mock_client.post("/pg/parse", json={"url": "https://x.example/a", "page_type": "real_estate_listing"}).json()
    assert r2["page_type"] == "real_estate_listing" and r2["router"]["used"] is False
    mock_client.post("/pg/config", json={"router": {"enabled": False}})
    r3 = mock_client.post("/pg/parse", json={"url": "https://cecotec.es/x"}).json()
    assert r3["router"]["used"] is False
    mock_client.post("/pg/config", json={"models": {"ecommerce_product": False}})
    r4 = mock_client.post("/pg/parse", json={"url": "https://cecotec.es/x"}).json()
    assert r4["fields"] == [] and any("disabled" in n for n in r4["notes"])
    assert mock_client.post("/pg/parse", json={"url": "ftp://x"}).status_code == 400
    assert mock_client.post("/pg/parse", json={"url": "https://x", "page_type": "recipe"}).status_code == 400


def _wait(client, cond, secs=30):
    t0 = time.time()
    while time.time() - t0 < secs:
        st = client.get("/pg/state").json()
        if cond(st):
            return st
        time.sleep(0.2)
    raise AssertionError(f"timed out: {st}")


import pytest  # noqa: E402

FIXTURE_HOSTS = {"generic": ({"homeware.example", "jewelry.example", "rentals.example"}, "jewelry.example",
                             "homeware.example"),
                 "real": ({"cecotec.es", "lucardi.nl", "junehomes.com"}, "lucardi.nl", "cecotec.es")}


@pytest.mark.parametrize("fixture", ["generic", pytest.param("real", marks=pytest.mark.skipif(
    not os.path.isfile(os.path.join(os.path.dirname(SHOTS), "run_demo.jsonl")), reason="fixtures/parse_samples.json and run_demo.jsonl (real shops' pages) are not in the public copy"))])
def test_run_lifecycle_mock(mock_client, fresh, monkeypatch, fixture):
    monkeypatch.setenv("PG_FIXTURE", fixture)
    want_hosts, repaired, climbed = FIXTURE_HOSTS[fixture]
    r = mock_client.post("/pg/run", json={"urls": [], "speed": 20}).json()
    assert r["mock"] is True and r["requests"] == 42 and r["run_id"]
    st = _wait(mock_client, lambda s: not s["running"] and s["counters"]["requests"] == 42, 40)
    c = st["counters"]
    assert c["laya"] + c["parser"] - c["both"] == 42 and c["jobs"] == 4 and c["repairs"] == 1 and c["cost_usd"] > 0
    assert 0 < c["saved_pct"] < 100
    hosts = {s["host"]: s for s in st["sites"]}
    assert set(hosts) == want_hosts
    assert hosts[repaired]["parser_version"] == 2 and hosts[climbed]["k"] == 10
    evs = mock_client.get("/pg/events/recent?n=1000").json()
    types = {e["type"] for e in evs}
    need = {"request.start", "fetch.done", "router.scores", "model.options", "model.pick", "result", "stack.update",
            "writer.start", "writer.attempt", "writer.done", "check.result", "shot.ready", "parser.active",
            "laya.check", "k.change", "repair.start"}
    if fixture == "real" and not os.path.isfile(os.path.join(SHOTS, "cecotec_es_A.png")):
        need.discard("shot.ready")  # the real shops' screenshots are not in a clean checkout (playground/.gitignore)
    assert need <= types, need - types
    assert all({"seq", "t", "type", "run_id", "request_id", "key", "data"} <= set(e) for e in evs)
    assert [e["seq"] for e in evs] == sorted(e["seq"] for e in evs)
    for e in [e for e in evs if e["type"] == "shot.ready"][:3]:
        assert mock_client.get(e["data"]["url"]).status_code == 200
    # stop in the middle, then a reset empties the counters
    mock_client.post("/pg/run", json={"speed": 1})
    time.sleep(0.5)
    assert mock_client.post("/pg/run/stop").json()["stopped"] is True
    assert mock_client.get("/pg/state").json()["running"] is False
    assert mock_client.post("/pg/reset").json() == {"ok": True}
    st = mock_client.get("/pg/state").json()
    assert st["counters"]["requests"] == 0 and st["sites"] == []


def test_events_sse_since(mock_client, fresh):
    fresh.BUS.emit("k.change", {"frm": 3, "to": 5}, key="a|ecommerce_product|/*")
    seq = fresh.BUS.recent(1)[0]["seq"]
    fresh.BUS.emit("k.change", {"frm": 5, "to": 10}, key="a|ecommerce_product|/*")
    from server import app  # the SSE generator itself, read until the backlog is out
    import asyncio

    async def first_events():
        from starlette.requests import Request
        scope = {"type": "http", "method": "GET", "path": "/pg/events", "headers": [], "query_string": b""}

        async def receive():
            await asyncio.sleep(3600)
        req = Request(scope, receive)
        route = next(r for r in app.routes if getattr(r, "path", "") == "/pg/events")
        resp = await route.endpoint(req, since=seq)
        out = []
        async for chunk in resp.body_iterator:
            out.append(chunk)
            if sum(c.count("data:") for c in out) >= 1:
                break
        return "".join(out)
    text = asyncio.run(first_events())
    assert '"to": 10' in text and '"to": 5' not in text


def test_pages_and_shots(mock_client):
    assert "Laya playground" in mock_client.get("/").text
    assert mock_client.get("/pg/shots/demo/generic_home_A.svg").status_code == 200
    if os.path.isfile(os.path.join(SHOTS, "cecotec_es_A.png")):  # the real shops' screenshots: local only
        assert mock_client.get("/pg/shots/demo/cecotec_es_A.png").status_code == 200
    for bad in ("/pg/shots/demo/..%2Fconfig.json", "/pg/shots/demo/x.txt", "/pg/shots/nope/a.png"):
        assert mock_client.get(bad).status_code == 404

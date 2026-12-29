"""The site inspector's endpoints (core/site_inspector.py): mock mode on the recorded fixture and the replay, live
mode on a minimal store (seeded from the fixture, plus the template columns), the in-page demo's fold, and the
guards (unknown sites, bad routes, paths that try to leave the screenshot folder)."""
import gzip
import json
import os
import shutil
import sqlite3
import time

import pytest

from conftest import DATA

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX_DB = os.path.join(HERE, "fixtures", "inspector", "recorded.db.gz")
NEEDS_RECORDED = pytest.mark.skipif(not os.path.isfile(FIX_DB), reason="fixtures/inspector/recorded.db.gz (recorded runs on real sites) is not in the public copy")
# the recorded run's shop screenshots are git-ignored (fixtures/inspector/.gitignore): a clone has none, and the tests
# that open them skip there (test_missing_screenshots_degrade covers a checkout without them)
NEEDS_SHOTS = pytest.mark.skipif(not os.path.isdir(os.path.join(HERE, "fixtures", "inspector", "shots", "msi.com")),
                                 reason="fixtures/inspector/shots/ is not in this checkout (git-ignored)")


def test_stdlib_inspect_not_shadowed():
    import inspect as std
    import server  # noqa: F401  (registers core.site_inspector)
    from core import site_inspector as mine
    assert hasattr(std, "signature") and std is not mine
    assert mine.__name__ == "core.site_inspector"


@NEEDS_RECORDED
def test_mock_sites_index(mock_client):
    d = mock_client.get("/pg/sites").json()
    assert d["mode"] == "mock"
    hosts = {s["host"]: s for s in d["sites"] if s["source"] == "recorded"}
    assert {"amazon.com", "msi.com", "cecotec.es", "empik.com", "langkilde-flagga.se"} <= set(hosts)
    for s in hosts.values():
        assert {"requests", "laya_calls", "parser_calls", "checks", "laya_saved_pct", "writer_cost_usd",
                "state"} <= set(s)
    assert hosts["msi.com"]["laya_saved_pct"] == pytest.approx(100 * (81 - 3) / 162, abs=0.1)
    assert hosts["langkilde-flagga.se"]["state"] == "DEGRADED"
    assert hosts["empik.com"]["state"] == "LEARNING"


@NEEDS_RECORDED
def test_mock_multi_structure_sites(mock_client):
    """A recorded run with several structures: one site, several page types and templates, each request's way to its key."""
    s = {x["host"]: x for x in mock_client.get("/pg/sites").json()["sites"]}
    assert s["ebay.com"]["keys"] == 4 and s["kleinanzeigen.de"]["keys"] == 3
    assert "several structures" in s["ebay.com"]["source_label"]
    h = mock_client.get("/pg/sites/ebay.com").json()
    by = {k["key"]: k for k in h["keys"]}
    t2 = by["ebay.com|vehicle_listing|/*|t2"]
    assert t2["template"] == "t2" and t2["pattern"] == "/*" and t2["resolution_counts"]
    sib = {x["key"]: x["similarity"] for x in t2["template_info"]["siblings"]}
    assert 0 <= sib["ebay.com|ecommerce_product|/*"] <= 1 and t2["template_info"]["distinctive"]
    assert " by the writer" not in t2["note"] and "test writer" in t2["note"]
    r = mock_client.get("/pg/sites/kleinanzeigen.de/requests").json()
    assert r["total"] == 108 and all(x["chosen_by"] for x in r["requests"])
    d = mock_client.get(f"/pg/requests/{r['requests'][0]['id']}").json()
    assert d["key_choice"]["chosen_by_text"] and d["key_choice"]["resolution"]
    b = mock_client.get("/pg/sites/ebay.com/build").json()
    j = next(k for k in b["keys"] if k["jobs"])["jobs"][0]
    assert j["provider"].startswith("none") and j["metered"] is True


@NEEDS_RECORDED
def test_mock_site_header_and_requests(mock_client):
    h = mock_client.get("/pg/sites/www.msi.com").json()
    assert h["host"] == "msi.com" and h["source"] == "recorded" and len(h["keys"]) == 1
    k = h["keys"][0]
    assert k["state"] == "ACTIVE" and k["k"] == 50 and k["k_ladder"] == [10, 25, 50, 100, 200]
    assert (k["n_laya"], k["n_parser"], k["n_checks"]) == (84, 81, 3) and k["writer_metered"] is False
    r = mock_client.get("/pg/sites/msi.com/requests").json()
    assert r["total"] == 162 and len(r["requests"]) == 162
    ids = [x["id"] for x in r["requests"]]
    assert ids == sorted(ids)  # in order
    both = mock_client.get("/pg/sites/msi.com/requests?route=both").json()
    assert both["total"] == 3 and all(x["route"] == "both" and x["overlap"] is not None for x in both["requests"])
    lay = mock_client.get("/pg/sites/msi.com/requests?route=laya&limit=5&offset=2").json()
    assert lay["total"] == 81 and len(lay["requests"]) == 5 and all(x["route"] == "laya" for x in lay["requests"])
    one = both["requests"][0]
    assert {"ts", "url", "route", "key", "fields_filled", "fields_total", "ms"} <= set(one)
    rec = mock_client.get("/pg/sites/msi.com/requests?limit=5&recent=1").json()
    assert rec["first_no"] == 158 and [x["id"] for x in rec["requests"]] == ids[-5:]  # the newest five, in order
    assert mock_client.get("/pg/sites/msi.com/requests?route=bogus").status_code == 400
    assert mock_client.get("/pg/sites/nosuch.example").status_code == 404


@NEEDS_SHOTS
def test_mock_request_detail(mock_client):
    rid = mock_client.get("/pg/sites/msi.com/requests?route=both").json()["requests"][0]["id"]
    d = mock_client.get(f"/pg/requests/{rid}").json()
    assert d["request"]["id"] == rid and d["request"]["route"] == "both"
    assert set(d["response"]) == {"data", "metadata"} and d["response"]["metadata"]["request_id"] == rid
    assert d["check"]["overlap"] == 1.0 and d["check"]["bad"] == []
    f = {x["name"]: x for x in d["fields"]}
    assert f["title"]["agree"] is True and f["title"]["laya_conf"] is not None and f["title"]["parser_source"]
    assert d["key_choice"]["mode"] == "host" and d["key_choice"]["pattern"] == "/*"
    assert d["router"] is None and "not recorded" in d["router_note"]
    assert d["options"] is None and d["options_note"]
    assert d["screenshot"]["url"].startswith("/pg/inspect/shots/recorded/msi.com/")
    assert mock_client.get(d["screenshot"]["url"]).status_code == 200
    assert mock_client.get("/pg/requests/999999999").status_code == 404
    assert mock_client.get("/pg/requests/abc").status_code == 404


@NEEDS_SHOTS
def test_mock_build_and_shots(mock_client):
    b = mock_client.get("/pg/sites/msi.com/build").json()["keys"][0]
    assert len(b["samples"]) == 84 and b["jobs"] and b["parsers"]
    j = b["jobs"][0]
    assert j["model"] == "coding-agent" and j["metered"] is False and j["secs"] > 0
    a = j["attempts"][0]
    assert a["agreement"] == pytest.approx(0.9823, abs=1e-3) and a["coverage"] is not None and a["verdicts"]
    assert "spec" not in a  # the specs travel once, in b["specs"]
    assert j["visual"]["pages"] and j["visual"]["verdicts"]
    assert all(u.startswith("/pg/inspect/shots/recorded/") for p in j["visual"]["pages"] for u in p["plain"] + p["outlined"])
    assert b["k_history"] == [{**b["k_history"][0], "frm": 25, "to": 50}]
    assert len(b["checks"]) == 3 and b["parsers"][0]["fields"]
    am = mock_client.get("/pg/sites/amazon.com/build").json()["keys"][0]
    assert am["diffs"] and am["diffs"][0]["lines"]  # two writer attempts with different fields
    lk = mock_client.get("/pg/sites/langkilde-flagga.se/build").json()["keys"][0]
    # 25 -> 10 after the 0.75 check; one request that still carried K 25 (requests run side by side) is no change
    assert [(x["frm"], x["to"], x["overlap"]) for x in lk["k_history"]] == [(25, 10, 0.75)]
    lh = mock_client.get("/pg/sites/langkilde-flagga.se").json()["keys"][0]
    lr = mock_client.get("/pg/sites/langkilde-flagga.se/requests?route=laya").json()["total"]
    lb = mock_client.get("/pg/sites/langkilde-flagga.se/requests?route=both").json()["total"]
    assert lh["n_laya"] == lr + lb and lh["n_checks"] == lb  # the tiles add up with the list's filters
    em = mock_client.get("/pg/sites/empik.com/build").json()["keys"][0]
    assert em["jobs"][0]["status"] == "failed" and "85%" in em["jobs"][0]["error"] and not em["parsers"]
    assert mock_client.get("/pg/sites/empik.com").json()["keys"][0]["last_job_status"] == "failed"
    sh = mock_client.get("/pg/sites/msi.com/shots").json()["shots"]
    assert len(sh) == 16 and {"plain", "outlined"} == {s["kind"] for s in sh}
    for s in sh[:4]:
        r = mock_client.get(s["url"])
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"


def test_shot_paths_stay_inside(mock_client):
    for bad in ("/pg/inspect/shots/recorded/../../server.py", "/pg/inspect/shots/recorded/msi.com/../../recorded.db.gz",
                "/pg/inspect/shots/recorded/msi.com/x.txt", "/pg/inspect/shots/other/msi.com/a.jpg",
                "/pg/inspect/shots/recorded/..%2F..%2Fserver.py"):
        assert mock_client.get(bad).status_code == 404, bad


def test_mock_replay_run_source(mock_client):
    r = mock_client.post("/pg/run", json={"speed": 40}).json()
    assert r["mock"] is True
    deadline = time.time() + 12
    run = []
    while time.time() < deadline:
        run = [s for s in mock_client.get("/pg/sites").json()["sites"] if s["source"] == "run"]
        if run and sum(s["requests"] for s in run) >= 20:
            break
        time.sleep(0.3)
    assert run, "the replay's sites never showed"
    host = run[0]["host"]
    reqs = mock_client.get(f"/pg/sites/{host}/requests").json()
    assert reqs["source"] == "run" and reqs["total"] >= 1
    rid = reqs["requests"][0]["id"]
    assert rid.startswith("run:")
    d = mock_client.get(f"/pg/requests/{rid}").json()
    assert d["router"] and d["router"]["pick"] and d["options"] and d["fields"]
    b = mock_client.get(f"/pg/sites/{host}/build").json()
    assert b["source"] == "run" and b["keys"][0]["samples"]


def test_fold_in_page_demo(mock_client):
    evs = json.load(open(os.path.join(HERE, "ui", "shared", "demo-run.json"), encoding="utf-8"))
    idx = mock_client.post("/pg/sites/fold", json={"events": evs}).json()
    assert {s["host"] for s in idx["sites"]} == {"homeware.example", "jewelry.example", "rentals.example"}
    b = mock_client.post("/pg/sites/fold", json={"events": evs, "host": "jewelry.example"}).json()
    assert set(b) >= {"site", "requests", "build", "shots", "details"}
    assert b["site"]["summary"]["requests"] == len(b["requests"]["requests"]) == len(b["details"])
    jb = b["build"]["keys"][0]
    assert jb["jobs"] and jb["k_history"] and jb["parsers"]
    assert any(j["reason"] == "repair" for j in jb["jobs"])  # the replay's repair shows as a job
    det = next(iter(b["details"].values()))
    assert det["source"] == "page" and "illustrative" not in det["response_note"]  # the page names its own run
    assert mock_client.post("/pg/sites/fold", json={"events": "x"}).status_code == 400
    assert mock_client.post("/pg/sites/fold", json={"events": evs, "host": "nosuch.example"}).status_code == 404


LIVE_DIR = os.path.join(DATA, "inspect-live")  # not minimal's own folder: the live tests' runs stay untouched


def _seed_live_store():
    """A minimal store as live mode writes it: the fixture's rows, one key given the template columns."""
    dst = LIVE_DIR
    os.makedirs(dst, exist_ok=True)
    p = os.path.join(dst, "autoparser.db")
    if os.path.exists(p):
        os.remove(p)
    mem = sqlite3.connect(":memory:")
    with open(FIX_DB, "rb") as f:
        mem.deserialize(gzip.decompress(f.read()))
    disk = sqlite3.connect(p)
    mem.backup(disk)
    mem.close()
    c = disk

    def add(table, col, typ):  # the fixture may carry these columns already (its multi-structure run)
        if col not in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    add("keys", "template", "TEXT")
    add("keys", "type_source", "TEXT")
    for col in ("chosen_by", "type_from", "template", "mismatch"):
        add("requests", col, "TEXT")
    add("requests", "similarity", "REAL")
    c.execute("UPDATE keys SET template='t1', type_source='given' WHERE host='msi.com'")
    rid = c.execute("SELECT id FROM requests WHERE key LIKE 'msi.com%' AND route='both' ORDER BY id LIMIT 1").fetchone()[0]
    c.execute("UPDATE requests SET chosen_by='signature', type_from='router', similarity=0.93 WHERE id=?", (rid,))
    meta = json.loads(c.execute("SELECT meta FROM outputs WHERE request_id=? AND source='response'", (rid,)).fetchone()[0])
    meta["key_parts"] = {"host": "msi.com", "page_type": "ecommerce_product", "pattern": "/*", "template": "t1"}
    meta["resolution"] = {"chosen_by": "signature", "type_from": "router", "similarity": 0.93, "threshold": 0.88,
                          "runner_up": {"key": "msi.com|ecommerce_product|/*|t2", "similarity": 0.71},
                          "candidates": 2, "router": {"type": "ecommerce_product", "score": 0.99, "ms": 31},
                          "guard": {"ok": True, "reason": None}}
    meta["page_type_mismatch"] = None
    c.execute("UPDATE outputs SET meta=? WHERE request_id=? AND source='response'", (json.dumps(meta), rid))
    c.commit()
    c.close()
    shots = os.path.join(dst, "shots", "msi.com")
    os.makedirs(shots, exist_ok=True)
    src = os.path.join(HERE, "fixtures", "inspector", "shots", "msi.com")
    for n in os.listdir(src)[:40]:
        shutil.copy(os.path.join(src, n), os.path.join(shots, n))
    return rid


@pytest.fixture()
def live_client(fresh):
    import server
    from fastapi.testclient import TestClient
    rid = _seed_live_store()
    server.MOCK = False
    from core import site_inspector as ins
    ins.LIVE._conn = None
    saved = ins.live_db_path, ins.live_shots_dir
    ins.live_db_path = lambda: os.path.join(LIVE_DIR, "autoparser.db")
    ins.live_shots_dir = lambda: os.path.join(LIVE_DIR, "shots")
    with TestClient(server.app) as c:
        c.seeded_rid = rid
        yield c
    ins.LIVE._conn.close() if ins.LIVE._conn else None
    ins.LIVE._conn = None
    ins.live_db_path, ins.live_shots_dir = saved
    server.MOCK = True


@NEEDS_SHOTS
def test_live_store(live_client):
    d = live_client.get("/pg/sites").json()
    assert d["mode"] == "live" and all(s["source"] == "live" for s in d["sites"])
    assert any(s["host"] == "msi.com" for s in d["sites"])
    h = live_client.get("/pg/sites/msi.com").json()
    k = h["keys"][0]
    assert h["source"] == "live" and k["template"] == "t1" and k["type_source"] == "given"
    r = live_client.get("/pg/sites/msi.com/requests?route=both").json()
    row = next(x for x in r["requests"] if x["id"] == live_client.seeded_rid)
    assert row["chosen_by"] == "signature" and row["similarity"] == pytest.approx(0.93)
    det = live_client.get(f"/pg/requests/{live_client.seeded_rid}").json()
    kc = det["key_choice"]
    assert kc["template"] == "t1" and kc["chosen_by"] == "signature" and "structure" in kc["chosen_by_text"]
    assert kc["resolution"]["runner_up"]["key"].endswith("|t2")
    assert det["router"]["pick"] == "ecommerce_product" and det["router"]["confidence"] == 0.99
    assert det["screenshot"]["url"].startswith("/pg/inspect/shots/live/")
    assert live_client.get(det["screenshot"]["url"]).status_code == 200
    b = live_client.get("/pg/sites/msi.com/build").json()["keys"][0]
    assert b["k_ladder"] and b["jobs"] and b["checks"]
    assert live_client.get("/pg/requests/run:r001").status_code == 404  # run ids are mock-only


def test_live_without_store(fresh):
    import server
    from fastapi.testclient import TestClient
    from core import site_inspector as ins
    if ins.LIVE._conn:
        ins.LIVE._conn.close()
    ins.LIVE._conn = None
    saved = ins.live_db_path
    ins.live_db_path = lambda: os.path.join(DATA, "inspect-none", "autoparser.db")  # a store not made yet
    server.MOCK = False
    try:
        with TestClient(server.app) as c:
            d = c.get("/pg/sites").json()
            assert d["sites"] == [] and d["live_store"] is False
            assert c.get("/pg/sites/msi.com").status_code == 404
    finally:
        ins.live_db_path = saved
        server.MOCK = True


@NEEDS_RECORDED
def test_missing_screenshots_degrade(mock_client, monkeypatch, tmp_path):
    """A checkout without the fixture's shop screenshots: no broken image, a note instead."""
    from core import site_inspector as ins
    monkeypatch.setattr(ins, "RECORDED_SHOTS", str(tmp_path))
    assert mock_client.get("/pg/sites/msi.com/shots").json()["shots"] == []
    rid = mock_client.get("/pg/sites/msi.com/requests?route=both").json()["requests"][0]["id"]
    d = mock_client.get(f"/pg/requests/{rid}").json()
    assert d["screenshot"] is None and d["screenshot_note"]
    b = mock_client.get("/pg/sites/msi.com/build").json()["keys"][0]
    assert all(not p["plain"] and not p["outlined"] for j in b["jobs"] for p in j["visual"]["pages"])


@NEEDS_RECORDED
def test_left_out_rows_are_said(mock_client):
    """Rows and tiles the fixture left out for personal data: the site says how many, next to the run as recorded,
    while its counts stay computed from the rows shown (so the tiles and the list agree)."""
    s = {x["host"]: x for x in mock_client.get("/pg/sites").json()["sites"]}
    lk = s["langkilde-flagga.se"]
    assert lk["requests"] == 174 and lk["laya_calls"] == 91 and lk["parser_calls"] == 87
    assert lk["left_out"] == {"requests": 6, "shots": 7, "why": "personal data",
                              "recorded": {"requests": 180, "laya": 94, "parser": 90, "checks": 4}}
    assert s["cecotec.es"]["left_out"]["requests"] == 0 and s["cecotec.es"]["left_out"]["shots"] == 1
    assert s["msi.com"]["left_out"] is None and s["ebay.com"]["left_out"] is None
    k = mock_client.get("/pg/sites/langkilde-flagga.se").json()["keys"][0]
    assert k["left_out"]["requests"] == 6 and k["recorded"]["requests"] == 180


@NEEDS_RECORDED
def test_mixed_run_notes(mock_client):
    """The multi-structure run says it is keyed by host on purpose and that its model answers were replayed (with the
    measured step times); the other sites carry no such note."""
    h = mock_client.get("/pg/sites/kleinanzeigen.de").json()
    rn = h["run_notes"]
    assert rn["pattern"].startswith("whole site (keyed by host on purpose")
    assert rn["latency"]["replayed"] is True and rn["latency"]["on"] == "CPU"
    m = {x["step"]: x["ms"] for x in rn["latency"]["measured"]}
    assert m == {"parser": 11.8, "fingerprint": 4.0, "key resolution": 0.3, "router": 1141,
                 "Laya on car pages": 1684, "Laya on product pages": 5563}
    assert mock_client.get("/pg/sites/ebay.com").json()["run_notes"] == rn
    assert mock_client.get("/pg/sites/msi.com").json()["run_notes"] is None

"""The UI folders: served at /<name>/, the default UI picked by env or ui.json, the repo's page at / itself, the old
design addresses redirected with their query, no path escapes; the generic demo fixture carries no value of the
recorded shops."""
import json
import os

import pytest

PG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture()
def ui_root(tmp_path, monkeypatch):
    """A throwaway playground/ui/ with two UIs, a shared folder and a folder that is not a UI."""
    from core import uis
    for name, manifest in (("alpha", {"title": "Alpha", "order": 2}), ("beta", {"title": "Beta", "order": 1})):
        d = tmp_path / name
        (d / "brand").mkdir(parents=True)
        (d / "index.html").write_text(f"<!doctype html><title>{name}</title>", encoding="utf-8")
        (d / "brand" / "logo.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
        (d / "ui.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "x.css").write_text("body{}", encoding="utf-8")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "readme.txt").write_text("not a UI", encoding="utf-8")
    monkeypatch.setattr(uis, "UI_ROOT", str(tmp_path))
    monkeypatch.delenv("PLAYGROUND_UI", raising=False)
    monkeypatch.delenv("PG_UI", raising=False)
    monkeypatch.delenv("PG_FIXTURE", raising=False)
    return tmp_path


def test_folders_are_served(mock_client, ui_root):
    r = mock_client.get("/alpha/")
    assert r.status_code == 200 and "<title>alpha</title>" in r.text and r.headers["cache-control"] == "no-cache"
    assert mock_client.get("/alpha/brand/logo.svg").headers["content-type"].startswith("image/svg+xml")
    assert mock_client.get("/shared/x.css").status_code == 200
    r = mock_client.get("/alpha", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/alpha/"
    for bad in ("/notes/readme.txt", "/alpha/%2e%2e/beta/ui.json", "/alpha/..%2f..%2fserver.py", "/nope/",
                "/alpha/missing.js", "/ui/x"):
        assert mock_client.get(bad).status_code == 404, bad
    from core import uis
    for name, path in (("alpha", "../beta/index.html"), ("alpha", "..\\..\\server.py"), ("pg", "health"),
                       ("ui", ""), ("notes", "readme.txt"), ("Alpha", "")):
        assert uis.resolve(name, path) is None, (name, path)
    assert mock_client.get("/pg/health").json()["mock"] is True  # the API still wins over a folder route
    # the same UI under /ui/<name>/
    assert "<title>alpha</title>" in mock_client.get("/ui/alpha/").text
    assert mock_client.get("/ui/alpha/brand/logo.svg").status_code == 200
    assert mock_client.get("/ui/alpha", follow_redirects=False).headers["location"] == "/ui/alpha/"
    assert mock_client.get("/ui/shared/x.css").status_code == 200
    assert mock_client.get("/ui/nope/").status_code == 404


def test_default_ui_and_repo_page(mock_client, ui_root, monkeypatch):
    from core import uis
    names = [u["name"] for u in mock_client.get("/pg/uis").json()["uis"]]
    assert names == ["beta", "alpha"]  # ui.json "order"
    # the repo's own page (REPO_DEFAULT) is served at / itself, query or not; no chooser any more
    monkeypatch.setattr(uis, "REPO_DEFAULT", "beta")
    for url in ("/", "/?view=2d", "/?view=3d&fixture=real"):
        r = mock_client.get(url, follow_redirects=False)
        assert r.status_code == 200 and "<title>beta</title>" in r.text and r.headers["cache-control"] == "no-cache", url
    assert mock_client.get("/pg/uis").json()["default"] == "beta"
    for url, to in (("/ui", "/"), ("/ui/", "/"), ("/ui/?view=2d&x=1", "/?view=2d&x=1")):
        r = mock_client.get(url, follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == to, url
    # an overlay only adds a folder whose ui.json says default: / goes there and keeps the query
    d = ui_root / "overlay"
    d.mkdir()
    (d / "index.html").write_text("<!doctype html><title>overlay</title>", encoding="utf-8")
    (d / "ui.json").write_text(json.dumps({"title": "Overlay", "default": True, "fixture": "real"}), encoding="utf-8")
    r = mock_client.get("/", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/overlay/"
    r = mock_client.get("/?view=2d&fixture=real", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/overlay/?view=2d&fixture=real"
    assert mock_client.get("/beta/").status_code == 200  # the repo's page stays reachable at /<name>/
    assert uis.fixture_pref() == "real"
    # the env var wins over any ui.json; naming the repo's page serves it at / again
    monkeypatch.setenv("PLAYGROUND_UI", "alpha")
    assert mock_client.get("/?a=1", follow_redirects=False).headers["location"] == "/alpha/?a=1"
    assert uis.fixture_pref() == "generic"
    monkeypatch.setenv("PLAYGROUND_UI", "beta")
    assert mock_client.get("/", follow_redirects=False).status_code == 200
    monkeypatch.setenv("PLAYGROUND_UI", "missing")  # names no folder: / falls back to the repo's page
    assert mock_client.get("/pg/uis").json()["default"] is None
    assert mock_client.get("/", follow_redirects=False).status_code == 200
    monkeypatch.setenv("PG_FIXTURE", "real")
    assert uis.fixture_pref() == "real"
    # PG_UI works like PLAYGROUND_UI; a DEFAULT file names the default when no env var is set
    monkeypatch.delenv("PLAYGROUND_UI")
    monkeypatch.setenv("PG_UI", "beta")
    assert uis.default_ui()[0] == "beta"
    monkeypatch.delenv("PG_UI")
    (ui_root / "DEFAULT").write_text("alpha\n", encoding="utf-8")
    assert uis.default_ui() == ("alpha", "playground/ui/DEFAULT")
    (ui_root / "DEFAULT").write_text("chooser", encoding="utf-8")  # names no folder: the next step decides
    assert uis.default_ui()[0] == "overlay"
    # the repo's own pick comes last: any overlay claim wins over it
    (ui_root / "DEFAULT").unlink()
    assert uis.default_ui()[0] == "overlay"
    (ui_root / "overlay" / "ui.json").write_text("{}", encoding="utf-8")
    assert uis.default_ui() == ("beta", "the repo's default (core/uis.py REPO_DEFAULT)")
    # no page at all: a plain 404 that says what is missing
    monkeypatch.setattr(uis, "REPO_DEFAULT", "gone")
    r = mock_client.get("/", follow_redirects=False)
    assert r.status_code == 404 and "playground/ui/gone/" in r.text


def test_old_design_addresses(mock_client, ui_root):
    """/v1/ was the 2D design, /v3/ the 3D one, /v2/ the one dropped on 18 Dec: all land on the one page, query kept."""
    for url, to in (("/v1/", "/?view=2d"), ("/v1", "/?view=2d"), ("/v1/index.html", "/?view=2d"),
                    ("/v3/", "/?view=3d"), ("/v3", "/?view=3d"), ("/v2/", "/"), ("/v2", "/"),
                    ("/ui/v1/", "/?view=2d"), ("/ui/v3", "/?view=3d"), ("/ui/v2/", "/"),
                    ("/v1/?fixture=real&x=1", "/?fixture=real&x=1&view=2d"), ("/v2/?a=b&c=", "/?a=b&c="),
                    ("/v3/?view=2d&k=v", "/?k=v&view=3d")):
        r = mock_client.get(url, follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"] == to, (url, r.status_code, r.headers.get("location"))
    for gone in ("/v1/view.css", "/v2/app.js", "/v3/viz.js", "/v4/"):  # the old files are not served
        assert mock_client.get(gone).status_code == 404, gone


def test_skill_and_svg_shots(mock_client):
    sk = mock_client.get("/pg/skill").json()
    assert sk["name"] == "parser-writer" and sk["text"].startswith("---") and "SKILL.md" in sk["path"]
    r = mock_client.get("/pg/shots/demo/generic_home_A.svg")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")


def test_repo_page():
    """The repo ships one page, playground/ui/play/: the default, served at /, never claiming "default" itself (an
    overlay's claim must win), no DEFAULT file, no folder that would shadow an old design's redirect."""
    from core import uis
    got = {u["name"] for u in uis.list_uis()}
    assert uis.REPO_DEFAULT == "play" and "play" in got
    assert not any(u["default"] for u in uis.list_uis() if u["name"] == "play")
    assert not os.path.isfile(os.path.join(uis.UI_ROOT, "DEFAULT"))
    assert not {"v1", "v2", "v3"} & got


def test_repo_page_served(mock_client):
    """/ is the one page: a 2D|3D switch, the tooltip text file it names, none of the old design names on it."""
    from core import uis
    if uis.default_ui()[0] not in (None, "play"):
        pytest.skip("an overlay names another default UI")
    r = mock_client.get("/")
    assert r.status_code == 200 and "<title>Laya playground" in r.text and 'id="view-switch"' in r.text
    for word in ("Schematic", "Workshop", "Ledger", "target=\"_blank\"", "window.open"):
        assert word not in r.text, word
    entries = mock_client.get("/play/tooltips.json").json()["entries"]
    assert len(entries) >= 30 and {"url", "fetch", "router", "writer", "checks", "kloop", "site"} <= set(entries)
    for k, v in entries.items():
        assert v.get("title") and v.get("text") and v.get("sources"), k
        assert v["text"].count(". ") <= 2, k  # 1 to 3 short sentences
    for asset in ("/play/viz2d.js", "/play/viz3d.js", "/play/view.css", "/play/view2d.css", "/shared/core.js",
                  "/_shared/inspector.js"):
        assert mock_client.get(asset).status_code == 200, asset


def test_generic_fixture_has_no_recorded_shop():
    for name in ("run_generic.jsonl", "parse_samples_generic.json"):
        text = open(os.path.join(PG, "fixtures", name), encoding="utf-8").read().lower()
        for word in ("cecotec", "lucardi", "junehomes", "june homes"):
            assert word not in text, (name, word)
    ui_demo = open(os.path.join(PG, "ui", "shared", "demo-run.json"), encoding="utf-8").read().lower()
    assert "cecotec" not in ui_demo and "../shared/shots/" in ui_demo

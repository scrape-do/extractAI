"""Live mode reads its models the way an outside team installs them: models/serving.json for the models and their
serving lines, SCRAPE_AI_MODELS for the folder the packs went into. No weights, no GPU: folders are faked."""
import os

import pytest

PLAY_IDS = {"ecommerce_product", "real_estate_listing", "listing_page", "news_article", "job_posting",
            "vehicle_listing", "hotel_or_travel", "local_business", "reviews", "event", "discussion", "router"}


@pytest.fixture()
def live(monkeypatch, tmp_path):
    from core import live
    monkeypatch.delenv("PG_MODELS_ROOT", raising=False)
    monkeypatch.setenv("SCRAPE_AI_MODELS", str(tmp_path))
    return live


def install(root, live, mid):
    d = os.path.join(root, *live.entry(mid)["folder"].split("/"))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "SHA256SUMS"), "w", encoding="utf-8") as f:
        f.write(f"{live.entry(mid).get('model_sha256') or '0' * 64}  model.safetensors\n")
    return d


def test_every_model_maps_to_serving_json(live):
    assert set(live.SID) == PLAY_IDS
    assert live.ptype("router") is None and live.ptype("local_business") == "local_business"
    assert live.SID["local_business"] == "business" and live.SID["ecommerce_product"] == "product"


def test_models_root_from_the_environment(live, monkeypatch, tmp_path):
    assert live.models_root() == os.path.abspath(str(tmp_path))
    monkeypatch.setenv("PG_MODELS_ROOT", str(tmp_path / "other"))
    assert live.models_root() == os.path.abspath(str(tmp_path / "other"))  # the playground's own override wins
    assert "does not exist" in live.why_not_live("ecommerce_product")


def test_no_folder_set(monkeypatch):
    from core import live
    monkeypatch.delenv("PG_MODELS_ROOT", raising=False)
    monkeypatch.setenv("SCRAPE_AI_MODELS", "")
    monkeypatch.setattr(live.SERVE, "_dotenv", lambda name: None)  # no .env value either
    assert live.models_root() is None
    assert live.why_not_live("ecommerce_product").startswith("no models folder: set SCRAPE_AI_MODELS")
    st = live.live_status()
    assert st["models_folder"] == "not set" and st["problems"] and not st["ready"]


def test_packs_installed_or_not(live, tmp_path, monkeypatch):
    assert live.why_not_live("ecommerce_product").startswith("not installed")
    install(tmp_path, live, "ecommerce_product")
    install(tmp_path, live, "router")
    assert live.why_not_live("ecommerce_product") is None and live.why_not_live("router") is None
    assert live.folder("ecommerce_product").startswith(os.path.abspath(str(tmp_path)))
    # a model with a pack that is not installed says how to install it
    assert live.why_not_live("real_estate_listing").startswith("not installed")
    # list pages are read by minimal's listing engine, which the playground does not call: mock mode only
    assert "listing engine" in live.why_not_live("listing_page") and live.model_info("listing_page")["state"] == "not live"
    assert live.model_info("reviews")["state"] == "not live"
    # a model without a pack (serving.json "pack": null) says so instead of failing
    monkeypatch.setitem(live.SERVING["models"][live.SID["news_article"]], "pack", None)
    assert live.why_not_live("news_article").startswith("no pack yet")
    info = live.model_info("news_article")
    assert info["state"] == "not live" and "no pack yet" in info["note"] and info["installed"] is False
    st = live.live_status()
    assert set(st["ready"]) == {"ecommerce_product", "router"} and "real_estate_listing" in st["not_live"]
    assert str(tmp_path) not in str(st)  # no folder paths in what the UI sees


def test_boot_environment_from_serving_json(live, tmp_path):
    install(tmp_path, live, "router")
    env = live.boot_switch_env()
    assert env["ROUTER_STATE"] == live.entry("router")["env"]["ROUTER_STATE"]
    assert env["LAYA_MAX_LEN"] == "1024" and env["ROUTER_MODEL"] == live.folder("router")
    pe = live.model_env("ecommerce_product")
    assert pe["OPT_FMT"] == "2" and pe["LAYA_MAX_LEN"] == "1024"


def test_switch_values_travel_between_processes():
    from core import switches as sw
    for v in (None, True, 3, 0.5, "x", {"sku": 0.05}, frozenset({"b", "a"}), {"a", "b"}, ["x", 1], ("t",)):
        e = sw.encode(v)
        assert e is not None and sw.decode(e) == v and type(sw.decode(e)) is type(v)
    assert sw.encode(object()) is None and sw.encode({"k": object()}) is None
    assert sw.encode(frozenset({"b", "a"})) == sw.encode(frozenset({"a", "b"}))  # stable across processes
    base = {"engine.OPT_FMT": sw.encode("1"), "engine.X": sw.encode(1), "engine.P": {"skip": "Pattern"}}
    model = {"engine.OPT_FMT": sw.encode("2"), "engine.X": sw.encode(1), "engine.P": {"skip": "Pattern"},
             "r2_readers.LIMIT": sw.encode(6)}
    vals, skipped = sw.diff(base, model)
    assert vals == {"engine.OPT_FMT": "2"} and skipped == []

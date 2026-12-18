"""The UI folders under playground/ui/: which exist, which one is the default, how a file in one is found.

A UI is a folder playground/ui/<name>/ with an index.html; the server serves it at /<name>/. An optional
playground/ui/<name>/ui.json describes it: {"title", "description", "default", "order", "fixture"} (all optional).

The default UI, first match wins:
  1. env PLAYGROUND_UI=<name> (server.py --ui <name> sets it; PG_UI is read too);
  2. the file playground/ui/DEFAULT, one line with a folder name (the repo never ships it; an overlay may add it);
  3. the folder whose ui.json says "default": true (an overlay adds such a folder; several: the first by name);
  4. REPO_DEFAULT below: the repo's own page, "play" (one page, a 2D map or a 3D scene).
The repo's own folders never say "default": true and the repo has no DEFAULT file, so an overlay never has to replace
a repo file. A UI is served at /<name>/ and also at /ui/<name>/; the repo's own page is served at / itself.
"""
import json
import os
import re

UI_ROOT = os.environ.get("PG_UI_DIR") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                         "ui")
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
REPO_DEFAULT = "play"  # the repo's own page (playground/ui/play/); an overlay still wins (steps 1 to 3)
RESERVED = {"pg", "ui", "shared"}
FIXTURES = ("generic", "real")


def _manifest(folder):
    p = os.path.join(folder, "ui.json")
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            m = json.load(f)
        return m if isinstance(m, dict) else {}
    except (OSError, ValueError):
        return {"error": "ui.json is not valid JSON"}


def list_uis():
    """Every UI folder, in order (ui.json "order", then name)."""
    out = []
    if not os.path.isdir(UI_ROOT):
        return out
    for name in sorted(os.listdir(UI_ROOT)):
        folder = os.path.join(UI_ROOT, name)
        if name in RESERVED or not NAME.match(name) or not os.path.isfile(os.path.join(folder, "index.html")):
            continue
        m = _manifest(folder)
        order = m.get("order") if isinstance(m.get("order"), (int, float)) else 50
        out.append({"name": name, "title": str(m.get("title") or name), "description": str(m.get("description") or ""),
                    "url": f"/{name}/", "default": m.get("default") is True, "order": order,
                    "fixture": m.get("fixture") if m.get("fixture") in FIXTURES else None,
                    "error": m.get("error")})
    out.sort(key=lambda u: (u["order"], u["name"]))
    return out


def default_ui():
    """(name or None, why). None means no UI folder matched: / falls back to REPO_DEFAULT."""
    var = "PLAYGROUND_UI" if os.environ.get("PLAYGROUND_UI") else "PG_UI"
    env = (os.environ.get(var) or "").strip()
    uis = list_uis()
    names = {u["name"] for u in uis}
    if env:
        if env in names:
            return env, var
        return None, f"{var}={env} names no UI folder (have: {', '.join(sorted(names)) or 'none'})"
    df = os.path.join(UI_ROOT, "DEFAULT")
    if os.path.isfile(df):
        try:
            with open(df, encoding="utf-8") as f:
                name = (f.read().strip().splitlines() or [""])[0].strip()
        except OSError:
            name = ""
        if name in names:
            return name, "playground/ui/DEFAULT"
    claim = sorted(u["name"] for u in uis if u["default"])
    if claim:
        why = f"ui/{claim[0]}/ui.json says default"
        if len(claim) > 1:
            why += f" (also claimed by {', '.join(claim[1:])}: the first by name wins)"
        return claim[0], why
    if REPO_DEFAULT in names:
        return REPO_DEFAULT, "the repo's default (core/uis.py REPO_DEFAULT)"
    return None, f"no UI folder matched and playground/ui/{REPO_DEFAULT}/ is missing"


def fixture_pref():
    """Which mock fixture to play: env PG_FIXTURE, else the default UI's ui.json "fixture", else generic."""
    env = (os.environ.get("PG_FIXTURE") or "").strip().lower()
    if env in FIXTURES:
        return env
    name, _ = default_ui()
    if name:
        for u in list_uis():
            if u["name"] == name and u["fixture"]:
                return u["fixture"]
    return "generic"


ASSET_DIRS = ("shared", "_shared")  # common files of several UIs (no index.html), served at /shared/ and /_shared/


def resolve(name, path):
    """The file to serve for /<name>/<path>, or None. Never leaves the UI's folder (or an asset folder)."""
    if name not in ASSET_DIRS and (not NAME.match(name or "") or name in ("pg", "ui")):
        return None
    base = os.path.realpath(os.path.join(UI_ROOT, name))
    if not os.path.isdir(base):
        return None
    if name not in ASSET_DIRS and not os.path.isfile(os.path.join(base, "index.html")):
        return None
    rel = (path or "").replace("\\", "/")
    if any(part in ("..",) for part in rel.split("/")):
        return None
    target = os.path.realpath(os.path.join(base, rel))
    if target != base and not target.startswith(base + os.sep):
        return None
    if os.path.isdir(target):
        target = os.path.join(target, "index.html")
    return target if os.path.isfile(target) else None

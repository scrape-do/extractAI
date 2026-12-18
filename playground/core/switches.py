"""The engine switches of one model's serving line, as module globals, so one playground process can serve several
models: models/serving.json gives each model its environment (its card's serving line), and the engine reads most of
those switches into module globals when it is imported. scripts/serve.py runs one model per process for that reason.

The playground keeps several models in one process instead (the router plus up to two page-type models), so it needs
each model's switches as values: this file imports the engine's switch modules in a short child process, once with the
playground's boot environment and once with the model's line on top, and keeps what differs. Around each parse,
core/live.py sets those globals and the model's environment (for the switches the engine reads at call time), and puts
the old values back afterwards. A value it cannot carry between processes (a compiled pattern, an object) is listed
in "skipped" and shown in /pg/health; none of the served models had one on 17 Dec 2026.

  python playground/core/switches.py <out.json>        (child process: dumps the globals of the current environment)
"""
import hashlib
import json
import os
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ENGINE = os.path.join(REPO, "minimal", "engine")
# the engine modules that read switches from the environment (grep os.environ minimal/engine/*.py)
MODULES = ("engine", "candidates", "cand_modes", "fields", "fix_codes", "brand_read", "spans", "speed", "re_finders",
           "re_bath2", "re_bed2", "re_price2", "r2_readers", "date_reader")
SKIP_NAMES = ("_SPECIALISTS", "ROUTER_MODEL", "_router", "_page_router")  # weights paths: loaded by the playground


def encode(v, depth=0):
    """A JSON form of a switch value, or None when it cannot travel between processes."""
    if v is None or isinstance(v, (bool, int, float, str)):
        return {"v": v}
    if depth > 2:
        return None
    if isinstance(v, (set, frozenset, list, tuple)):
        items = [encode(x, depth + 1) for x in v]
        if any(i is None for i in items):
            return None
        kind = {set: "set", frozenset: "frozenset", list: "list", tuple: "tuple"}[type(v)] if type(v) in (
            set, frozenset, list, tuple) else None
        if kind is None:
            return None
        if kind in ("set", "frozenset"):   # unordered: a stable order, so equal sets compare equal across processes
            items = sorted(items, key=lambda i: json.dumps(i, sort_keys=True))
        return {kind: items}
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if not isinstance(k, (str, int, float)):
                return None
            e = encode(x, depth + 1)
            if e is None:
                return None
            out[json.dumps(k)] = e
        return {"dict": out}
    return None


def decode(e):
    if "v" in e:
        return e["v"]
    for kind, cls in (("set", set), ("frozenset", frozenset), ("list", list), ("tuple", tuple)):
        if kind in e:
            return cls(decode(x) for x in e[kind])
    if "dict" in e:
        return {json.loads(k): decode(x) for k, x in e["dict"].items()}
    raise ValueError("unknown switch encoding")


def dump():
    """{"module.NAME": encoded value or {"skip": type}} for the switch modules, in this process's environment."""
    sys.path.insert(0, ENGINE)
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"   # "-1", not "": on Windows an empty value deletes the variable
    out = {}
    for name in MODULES:
        if not os.path.exists(os.path.join(ENGINE, name + ".py")):
            continue
        mod = __import__(name)
        for k, v in vars(mod).items():
            if k.startswith("__") or isinstance(v, types.ModuleType) or k in SKIP_NAMES:
                continue
            if callable(v) and not isinstance(v, type):
                continue   # functions are code, not switches
            e = encode(v)
            out[f"{name}.{k}"] = e if e is not None else {"skip": type(v).__name__}
    return out


def signature(serving_path):
    """Changes when models/serving.json or any engine file changes: the cache key of the snapshots."""
    h = hashlib.sha256()
    with open(serving_path, "rb") as f:
        h.update(f.read())
    for n in sorted(os.listdir(ENGINE)):
        if n.endswith(".py"):
            st = os.stat(os.path.join(ENGINE, n))
            h.update(f"{n}:{st.st_size}:{int(st.st_mtime)}".encode())
    return h.hexdigest()[:16]


def snapshot(env, timeout=300):
    """Run this file in a child process with `env` on top of a clean environment; -> its dump."""
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".json", prefix="pg-switches-")
    os.close(fd)
    child = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "SystemRoot", "TEMP", "TMP", "HOME",
                                                           "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PYTHONPATH")}
    child.update({k: str(v) for k, v in env.items()})
    try:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), path], env=child, capture_output=True,
                           text=True, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"switch snapshot failed: {(r.stderr or r.stdout).strip()[-300:]}")
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def diff(base, model):
    """-> ({"module.NAME": value}, [skipped names]) of what the model's line changes."""
    vals, skipped = {}, []
    for k, e in model.items():
        if k not in base or base[k] == e:
            continue   # a module the baseline did not import holds constants, not switches
        if "skip" in e:
            skipped.append(k)
            continue
        vals[k] = decode(e)
    return vals, skipped


if __name__ == "__main__":
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(dump(), f)

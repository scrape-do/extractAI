"""Step 5: package a trained model for the API and switch it, against the models contract of minimal/ (core/models.py):
models/<page_type>/<model_id>/ + models/manifest.json (schema 1: per page type "active", "shadow", "shadow_sample" and
"models" {id: {sha256 of model.safetensors, files {path: sha256}, trained, base, eval, source}}), swapped live by
POST /v1/admin/reload and read back from GET /v1/models.

  python training/package_model.py package  --models-root <api>/models --page-type ecommerce_product --model-id X \
                                            --model-dir <round>/ckpt/X-s2 --gate-report <round>/gate_X.json --data-card <round>/data_card.json
  python training/package_model.py shadow   --models-root ... --page-type ... --model-id X --sample 0.1 [--url http://host:8080]
  python training/package_model.py promote  --models-root ... --page-type ... --model-id X --gate-report ... [--url ...]
  python training/package_model.py rollback --models-root ... --page-type ... [--url ...]      (once per promote)
  python training/package_model.py verify   --models-root ...
Every command takes --dry-run (prints the manifest change, writes nothing, calls nothing); <command> --help explains it.

Rules: files of 1 MB and more are hard links when the source is on the same drive (no extra disk), smaller ones copied;
checkpoint_*/ folders are left out (as minimal/bundle.py does). The manifest is written atomically. promote needs a
gate report whose decision is PROMOTE and keeps the previous active model as "previous" for rollback; no model folder is
ever deleted here. The admin token comes from env SDOAI_ADMIN_TOKEN and is never printed.
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")   # the same checks as minimal/core/models.read_manifest
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
LINK_MIN = 1 << 20


def model_files(src):
    out = []
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if not d.startswith("checkpoint"))
        for fn in sorted(files):
            out.append(os.path.relpath(os.path.join(root, fn), src).replace(os.sep, "/"))
    return out


def place(src, dst, dry):
    st = {"linked": 0, "copied": 0, "bytes_linked": 0, "bytes_copied": 0}
    for rel in model_files(src):
        s, d = os.path.join(src, rel), os.path.join(dst, rel)
        size = os.path.getsize(s)
        big = size >= LINK_MIN
        kind = "linked" if big and os.path.splitdrive(os.path.abspath(s))[0].lower() == os.path.splitdrive(os.path.abspath(d))[0].lower() else "copied"
        st[kind] += 1
        st["bytes_" + kind] += size
        if dry:
            continue
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if os.path.exists(d):
            if lib.sha256_file(s) == lib.sha256_file(d):
                continue
            raise SystemExit(f"STOP: {d} exists and differs from {s}: a model id is never reused for other weights")
        if kind == "linked":
            os.link(s, d)
        else:
            shutil.copy2(s, d)
    return st


def entry_for(folder, source, gate, card, parent, trained):
    files = {rel: lib.sha256_file(os.path.join(folder, rel)) for rel in model_files(folder)}
    cfg = json.load(open(os.path.join(folder, "rl_agent_config.json"), encoding="utf-8"))
    ev = {}
    rp = os.path.join(folder, "report.json")
    if os.path.exists(rp):
        rep = json.load(open(rp, encoding="utf-8"))
        a = rep.get("after") or {}
        ev["checkpoint_eval_questions"] = {k: a.get(k) for k in ("all", "pick", "verify", "questions")}
        ev["train_items"] = (rep.get("train") or {}).get("train_items") if isinstance(rep.get("train"), dict) else None
    if gate:
        ev["gate"] = {"decision": gate["decision"], "vs": gate["live"],
                      "sets": {s["set"]: {"pct": s["cand_pct"], "live_pct": s["live_pct"], "delta_pts": s["delta_pts"],
                                          "values": s["values"], "key": s["key"]} for s in gate["sets"]}}
    if card:
        ev["data"] = {"round": card.get("round"), "export_window": card.get("export_window"), "pages": card.get("pages"),
                      "label_sources": card.get("label_sources_used"), "ai_written_labels": card.get("ai_written_labels")}
    weights = os.path.join(folder, "model.safetensors")
    return {"sha256": files.pop("model.safetensors"), "files": files,
            "trained": trained or time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(weights))),
            "base": cfg.get("encoder"), "parent": parent, "eval": ev, "source": source,
            "size_mb": round(sum(os.path.getsize(os.path.join(folder, r)) for r in model_files(folder)) / 1e6)}


def read_manifest(path):
    if not os.path.exists(path):
        return {"schema": 1, "page_types": {}}
    return json.load(open(path, encoding="utf-8"))


def check(man):
    errs = []
    if man.get("schema") != 1:
        errs.append("schema must be 1")
    for pt, e in (man.get("page_types") or {}).items():
        for mid, m in (e.get("models") or {}).items():
            if not ID_RE.match(mid):
                errs.append(f"{pt}.models.{mid}: bad id")
            if not SHA_RE.match(str(m.get("sha256", ""))):
                errs.append(f"{pt}.models.{mid}: sha256 missing")
        for role in ("active", "shadow"):
            if e.get(role) is not None and e[role] not in (e.get("models") or {}):
                errs.append(f"{pt}.{role} = {e[role]} is not in models")
        if not 0 <= float(e.get("shadow_sample", 0) or 0) <= 1:
            errs.append(f"{pt}.shadow_sample out of 0-1")
    return errs


def save(path, man, dry, what):
    errs = check(man)
    if errs:
        raise SystemExit("STOP: manifest would be invalid: " + "; ".join(errs))
    man["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    print(f"manifest {'(dry run, not written)' if dry else '->'} {path}: {what}")
    if not dry:
        lib.write_json(path, man)


def http(url, method="GET"):
    req = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
    tok = os.environ.get("SDOAI_ADMIN_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, {"error": e.read().decode("utf-8", "replace")[:500]}


def reload_and_verify(base_url, pt, want_id, want_sha, dry):
    """POST /v1/admin/reload, then GET /v1/models: the page type must serve want_id with the manifest's sha256."""
    if not base_url:
        print("no --url: reload the service yourself (POST /v1/admin/reload) and check GET /v1/models")
        return True
    base_url = base_url.rstrip("/")
    print(f"  $ POST {base_url}/v1/admin/reload   (Authorization: Bearer $SDOAI_ADMIN_TOKEN)")
    print(f"  $ GET  {base_url}/v1/models          (expect {pt} active = {want_id}, sha256 {str(want_sha)[:12]}...)")
    if dry:
        return True
    code, rep = http(base_url + "/v1/admin/reload", "POST")
    print(f"  reload: HTTP {code} {json.dumps((rep.get('page_types') or {}).get(pt, rep))[:300]}")
    code, view = http(base_url + "/v1/models")
    act = (((view.get("page_types") or {}).get(pt) or {}).get("active") or {})
    ok = code == 200 and act.get("model_id") == want_id and (want_sha is None or act.get("sha256") == want_sha)
    print(f"  serving: {act.get('model_id')} sha256 {str(act.get('sha256'))[:12]}... -> {'OK' if ok else 'MISMATCH'}")
    return ok


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--models-root", required=True, help="the API's models/ folder (holds manifest.json)")
    common.add_argument("--dry-run", action="store_true", help="print the manifest change; write nothing, call nothing")
    pt = argparse.ArgumentParser(add_help=False)
    pt.add_argument("--page-type", required=True, choices=lib.PAGE_TYPES + ("listing_page",))
    url = argparse.ArgumentParser(add_help=False)
    url.add_argument("--url", default="", help="the running API, e.g. http://127.0.0.1:8080: POST /v1/admin/reload, then "
                                               "GET /v1/models must show the expected model and sha256")
    sub = ap.add_subparsers(dest="command", required=True, metavar="{package,shadow,promote,rollback,verify}")
    p = sub.add_parser("package", parents=[common, pt], help="place a trained model and add its manifest entry",
                       description="Place a trained checkpoint at <models-root>/<page-type>/<model-id>/ (files of 1 MB "
                       "and more hard-linked on the same drive, the rest copied, checkpoint_*/ left out) and add its "
                       "manifest entry. The new model is neither active nor shadow. A model id is never reused.")
    p.add_argument("--model-id", required=True)
    p.add_argument("--model-dir", required=True, help="the trained checkpoint folder")
    p.add_argument("--gate-report", help="eval_gate.py's json (its numbers go into the entry's eval)")
    p.add_argument("--data-card", help="build_dataset.py's data_card.json")
    p.add_argument("--parent", help="the model this one continued from")
    p.add_argument("--trained", help="YYYY-MM-DD (default: the weights' file date)")
    p = sub.add_parser("shadow", parents=[common, pt, url], help="run a packaged model as shadow on a share of requests",
                       description="Set the page type's shadow model: on --sample of the requests it parses the same page "
                       "after the response is sent; differences go to <AP_DATA_DIR>/shadow/<page_type>.jsonl.")
    p.add_argument("--model-id", required=True)
    p.add_argument("--sample", type=float, default=0.1, help="share of requests the shadow model also parses (0-1)")
    p = sub.add_parser("promote", parents=[common, pt, url], help="make a packaged model the active one",
                       description="Make a packaged model active. Needs eval_gate.py's report with decision PROMOTE for "
                       "this model id; the model it replaces is recorded as 'previous' for one rollback. A drill or a "
                       "first install without a gate needs --force-no-gate '<reason>' (kept in the manifest history).")
    p.add_argument("--model-id", required=True)
    p.add_argument("--gate-report", help="eval_gate.py's json for this model")
    p.add_argument("--force-no-gate", default="", help="promote without a PROMOTE gate report; the reason is logged")
    p = sub.add_parser("rollback", parents=[common, pt, url], help="go back to the model the last promote replaced",
                       description="Make the recorded 'previous' model active again, once. A second rollback is refused "
                       "(nothing is recorded to go back to); to go forward again, promote that model. --to <id> switches "
                       "to any packaged model instead (logged as a switch).")
    p.add_argument("--to", help="switch to this packaged model id instead of the recorded previous one")
    sub.add_parser("verify", parents=[common], help="re-hash every packaged file against the manifest",
                   description="Re-hash every file of every model in the manifest and check the manifest's shape. "
                   "Exit 1 on any missing or changed file.")
    return ap


def main():
    a = build_parser().parse_args()
    path = os.path.join(a.models_root, "manifest.json")
    man = read_manifest(path)
    pts = man.setdefault("page_types", {})

    if a.command == "verify":
        bad = 0
        for pt, e in pts.items():
            for mid, m in (e.get("models") or {}).items():
                folder = os.path.join(a.models_root, pt, mid)
                want = {"model.safetensors": m["sha256"], **(m.get("files") or {})}
                miss = [r for r in want if not os.path.exists(os.path.join(folder, r))]
                diff = [r for r, h in want.items() if r not in miss and lib.sha256_file(os.path.join(folder, r)) != h]
                ok = not miss and not diff
                bad += not ok
                tag = " ".join(t for t, on in (("ACTIVE", e.get("active") == mid), ("SHADOW", e.get("shadow") == mid),
                                                ("previous", e.get("previous") == mid)) if on)
                print(f"{pt}/{mid} {tag}: {'OK' if ok else f'missing {miss} differs {diff}'}")
        errs = check(man)
        print("manifest:", "OK" if not errs else errs)
        sys.exit(1 if bad or errs else 0)

    e = pts.setdefault(a.page_type, {"active": None, "shadow": None, "shadow_sample": 0.0, "models": {}})
    e.setdefault("models", {})
    gate = json.load(open(a.gate_report, encoding="utf-8")) if getattr(a, "gate_report", None) else None
    now = time.strftime("%Y-%m-%dT%H:%M:%S")

    if a.command == "package":
        if not ID_RE.match(a.model_id):
            sys.exit(f"bad model id {a.model_id!r}")
        if a.model_id in e["models"]:
            sys.exit(f"{a.page_type}/{a.model_id} is already in the manifest: a new model gets a new id")
        if not os.path.exists(os.path.join(a.model_dir, "model.safetensors")):
            sys.exit(f"STOP: {a.model_dir} has no model.safetensors")
        dst = os.path.join(a.models_root, a.page_type, a.model_id)
        st = place(a.model_dir, dst, a.dry_run)
        print(f"files: {st['linked']} hard-linked ({st['bytes_linked'] / 1e6:.0f} MB, no extra disk), "
              f"{st['copied']} copied ({st['bytes_copied'] / 1e6:.1f} MB) -> {dst}")
        card = json.load(open(a.data_card, encoding="utf-8")) if a.data_card else None
        entry = entry_for(a.model_dir if a.dry_run else dst, f"training/{(card or {}).get('round') or 'manual'}", gate, card,
                          a.parent, a.trained)
        e["models"][a.model_id] = entry
        print(json.dumps({a.page_type: {"models": {a.model_id: {**entry, "files": f"{len(entry['files'])} files"}}}}, indent=1)[:2500])
        save(path, man, a.dry_run, f"{a.page_type}/{a.model_id} added (not active, not shadow)")
        return

    if a.command == "shadow":
        if a.model_id not in e["models"]:
            sys.exit(f"{a.model_id} is not packaged under {a.page_type}")
        e["shadow"], e["shadow_sample"] = a.model_id, a.sample
        save(path, man, a.dry_run, f"{a.page_type} shadow = {a.model_id} on {a.sample:.0%} of requests")
        reload_and_verify(a.url, a.page_type, e.get("active"), (e["models"].get(e.get("active")) or {}).get("sha256"), a.dry_run)
        print("watch: <AP_DATA_DIR>/shadow/" + a.page_type + ".jsonl (field differences, active vs shadow)")
        return

    if a.command == "promote":
        if a.model_id not in e["models"]:
            sys.exit(f"{a.model_id} is not packaged under {a.page_type}")
        if e.get("active") == a.model_id:
            sys.exit(f"{a.model_id} is already active for {a.page_type}")
        decision = (gate or {}).get("decision")
        if decision != "PROMOTE" and not a.force_no_gate:
            sys.exit(f"REFUSED: the gate report says {decision or 'nothing (no --gate-report)'}; only PROMOTE goes live "
                     f"(--force-no-gate '<reason>' overrides, and the reason is kept in the manifest history)")
        if (gate or {}).get("candidate") not in (None, a.model_id) and not a.force_no_gate:
            sys.exit(f"REFUSED: the gate report is about {gate['candidate']}, not {a.model_id}")
        old = e.get("active")
        e["previous"], e["active"] = old, a.model_id
        e.pop("rolled_back", None)
        if e.get("shadow") == a.model_id:
            e["shadow"], e["shadow_sample"] = None, 0.0
        e.setdefault("history", []).append({"ts": now, "action": "promote", "from": old, "to": a.model_id, "gate": decision,
                                            "override": a.force_no_gate or None})
        save(path, man, a.dry_run, f"{a.page_type} active {old} -> {a.model_id} (previous = {old}, kept for one rollback)")
        ok = reload_and_verify(a.url, a.page_type, a.model_id, e["models"][a.model_id]["sha256"], a.dry_run)
        print(f"rollback: python training/package_model.py rollback --models-root {a.models_root} --page-type {a.page_type}"
              + (f" --url {a.url}" if a.url else ""))
        sys.exit(0 if ok else 1)

    if a.command == "rollback":
        old = e.get("active")
        if a.to:
            if a.to not in e["models"]:
                sys.exit(f"{a.to} is not packaged under {a.page_type}")
            to, action = a.to, "switch"
        else:
            to, action = e.get("previous"), "rollback"
            if not to:
                rb = e.get("rolled_back")
                sys.exit(f"REFUSED: nothing to roll back for {a.page_type} (no recorded previous model)."
                         + (f" It was already rolled back from {rb['from']} to {rb['to']} at {rb['ts']}; to go forward "
                            f"again, promote {rb['from']} with its gate report." if rb else ""))
        e["active"], e["previous"] = to, None  # one rollback per promote: a second one is refused, never a flip back
        e["rolled_back"] = {"from": old, "to": to, "ts": now}
        e.setdefault("history", []).append({"ts": now, "action": action, "from": old, "to": to})
        save(path, man, a.dry_run, f"{a.page_type} active {old} -> {to} ({action})")
        sys.exit(0 if reload_and_verify(a.url, a.page_type, to, e["models"][to]["sha256"], a.dry_run) else 1)


if __name__ == "__main__":
    main()

"""Screenshot answer key without the API: the same screenshots, visible text and rules as bench/gold_label.py, written
to a folder so a labeller that is not an API call (an agent on another model, a person) can fill it in, and collected
back into gold_label.py's output format. 26 Nov 2026 (the second fresh set of the product-v10 round).

  python bench/gold_pack.py pack    --tasks <tasks.jsonl> --dir <folder> [--limit N] [--workers 4]
      <folder>/pages/0001_1.png 0001_2.png 0001.txt   screenshots (top, then below) and the page's URL and visible text
      <folder>/index.jsonl                            one row per page: n, url, tiles | error
      <folder>/INSTRUCTIONS.md                        gold_label.py's rules and the answer format
  python bench/gold_pack.py collect --dir <folder> --out <gold.jsonl> [--model <who labelled>]
      <folder>/answers/0001.json -> one row per page {url, model, tiles, gold}; answers that break the schema are listed

Resumable: `pack` skips pages whose row is already in index.jsonl. The pages are rendered from the task's `hidden`
HTML (markup removed), exactly as gold_label.py does, so the labeller cannot see the page's structured data.
"""
import argparse
import concurrent.futures
import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gold_label as gl  # noqa: E402  (its SYSTEM rules, SCHEMA, visible_text and Shooter settings; no API call on import)

_lock = threading.Lock()


def _render(n, task, pages_dir):
    shot = gl.shooter().shoot(task["hidden"], task["url"])
    if not shot["tiles"]:
        return {"n": n, "url": task["url"], "error": f"render: {shot['error']}"}
    for i, png in enumerate(shot["tiles"], 1):
        with open(os.path.join(pages_dir, f"{n:04d}_{i}.png"), "wb") as f:
            f.write(png)
    with open(os.path.join(pages_dir, f"{n:04d}.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(f"URL: {task['url']}\n\nVisible text of the page (from around the main heading):\n{gl.visible_text(task['hidden'])}\n")
    return {"n": n, "url": task["url"], "tiles": len(shot["tiles"])}


def instructions(page_type):
    system, schema, what = gl.PROMPTS[page_type]
    keys = "\n".join(f"- `{k}`: {json.dumps(v, ensure_ascii=False)}" for k, v in schema["properties"].items())
    return (f"# Answer key for the {what} of each page\n\n{system}\n\n## What you get per page\n\n"
            "`pages/NNNN_1.png` (top of the page), `pages/NNNN_2.png` (the part below it, when the page is longer) and "
            "`pages/NNNN.txt` (the URL and the page's visible text from around the main heading).\n\n"
            "## What you write per page\n\n`answers/NNNN.json`: one JSON object with exactly these keys (null where the page "
            f"does not show the value):\n\n{keys}\n\n`notes`: one short sentence on anything doubtful, else an empty string.\n"
            "Look at the screenshots first; use the text to copy values exactly. Judge each page on its own.\n")


def cmd_pack(a):
    pages_dir = os.path.join(a.dir, "pages")
    os.makedirs(pages_dir, exist_ok=True)
    os.makedirs(os.path.join(a.dir, "answers"), exist_ok=True)
    tasks = [json.loads(l) for l in open(a.tasks, encoding="utf-8") if l.strip()]
    tasks = [t for t in tasks if t.get("site_type") == a.type and t.get("hidden")]
    if a.limit:
        tasks = tasks[: a.limit]
    idx_path = os.path.join(a.dir, "index.jsonl")
    done = {}
    if os.path.exists(idx_path):
        for l in open(idx_path, encoding="utf-8"):
            if l.strip():
                r = json.loads(l)
                done[r["url"]] = r
    open(os.path.join(a.dir, "INSTRUCTIONS.md"), "w", encoding="utf-8", newline="\n").write(instructions(a.type))
    todo = [(n, t) for n, t in enumerate(tasks, 1) if t["url"] not in done]
    print(f"{len(tasks)} pages, {len(done)} already rendered, {len(todo)} to go", flush=True)
    k = 0
    with open(idx_path, "a", encoding="utf-8", newline="\n") as out, concurrent.futures.ThreadPoolExecutor(a.workers) as pool:
        futs = {pool.submit(_render, n, t, pages_dir): (n, t) for n, t in todo}
        for f in concurrent.futures.as_completed(futs):
            n, t = futs[f]
            try:
                row = f.result()
            except Exception as e:
                row = {"n": n, "url": t["url"], "error": f"{type(e).__name__}: {e}"[:300]}
            with _lock:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
                out.flush()
                k += 1
                if k % 25 == 0 or "error" in row:
                    print(f"{k}/{len(todo)}" + (f" ERROR {row['url'][:70]}: {row['error']}" if "error" in row else ""), flush=True)
    print(f"PACK-OK {a.dir}", flush=True)


_TYPES = {"string": str, "number": (int, float), "integer": int, "boolean": bool}


def _valid(g, schema):
    if not isinstance(g, dict):
        return "not an object"
    for k in schema["required"]:
        if k not in g:
            return f"missing {k}"
    for k, spec in schema["properties"].items():
        v = g.get(k)
        kinds = [x.get("type") for x in spec.get("anyOf", [spec])]
        if v is None:
            if "null" not in kinds:
                return f"{k} is null"
            continue
        if isinstance(v, bool) and "boolean" not in kinds:
            return f"{k}: {v!r} is a boolean"
        if not any(isinstance(v, _TYPES[t]) for t in kinds if t in _TYPES):
            return f"{k}: {v!r} is not {'/'.join(kinds)}"
        if "enum" in spec and v not in spec["enum"]:
            return f"{k}: {v!r} not in {spec['enum']}"
    return None


def cmd_collect(a):
    schema = gl.PROMPTS[a.type][1]
    rows = [json.loads(l) for l in open(os.path.join(a.dir, "index.jsonl"), encoding="utf-8") if l.strip()]
    rows.sort(key=lambda r: r["n"])
    ok = bad = missing = 0
    with open(a.out, "w", encoding="utf-8", newline="\n") as out:
        for r in rows:
            if "error" in r:
                out.write(json.dumps({"url": r["url"], "error": r["error"]}, ensure_ascii=False) + "\n")
                continue
            p = os.path.join(a.dir, "answers", f"{r['n']:04d}.json")
            if not os.path.exists(p):
                missing += 1
                continue
            try:
                g = json.load(open(p, encoding="utf-8"))
                why = _valid(g, schema)
            except ValueError as e:
                g, why = None, f"not JSON: {e}"
            if why:
                bad += 1
                print(f"BAD {r['n']:04d}: {why}")
                continue
            ok += 1
            out.write(json.dumps({"url": r["url"], "model": a.model, "tiles": r["tiles"],
                                  "gold": {k: g[k] for k in schema["properties"]}}, ensure_ascii=False) + "\n")
    print(f"COLLECT: {ok} answers, {bad} breaking the schema, {missing} not written yet, "
          f"{sum('error' in r for r in rows)} pages that did not render -> {a.out}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack")
    p.add_argument("--tasks", required=True)
    p.add_argument("--dir", required=True)
    p.add_argument("--type", default="ecommerce_product")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--workers", type=int, default=4)
    p = sub.add_parser("collect")
    p.add_argument("--dir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--type", default="ecommerce_product")
    p.add_argument("--model", default="agent")
    a = ap.parse_args()
    {"pack": cmd_pack, "collect": cmd_collect}[a.cmd](a)


if __name__ == "__main__":
    main()

"""Add the list-pages model to minimal/'s manifest, so the HTTP service can serve page type listing_page.

Not needed with today's scripts/serve.py: `serve.py manifest` and `serve.py minimal` write this entry themselves when
the list-pages pack is installed. On a manifest that has it, this script changes nothing and says so; it adds the
entry only to a manifest written by an older serve.py (or run `python scripts/serve.py manifest` again).

    python docs/stacks/examples/add_listing_to_manifest.py        # adds listing_page from the installed pack

The entry follows minimal/README.md (Models contract, Listing pages): kind "listing", the sha256 of
model.safetensors, and the sha256 of every other model file from the pack's SHA256SUMS. The manifest is rewritten
atomically. Models root: --models, else SCRAPE_AI_MODELS. Standard library only.
"""
import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def sums(folder):
    out = {}
    with open(os.path.join(folder, "SHA256SUMS"), encoding="utf-8") as f:
        for line in f:
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                name = parts[1].strip().lstrip("*").replace("\\", "/")
                while name.startswith("./"):
                    name = name[2:]
                out[name] = parts[0].lower()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--models", default=os.environ.get("SCRAPE_AI_MODELS"))
    a = ap.parse_args()
    if not a.models:
        sys.exit("set SCRAPE_AI_MODELS or pass --models <the folder the packs were installed into>")
    with open(os.path.join(REPO, "models", "serving.json"), encoding="utf-8") as f:
        m = json.load(f)["models"]["list-pages"]
    folder = os.path.join(a.models, *m["folder"].split("/"))
    if not os.path.exists(os.path.join(folder, "SHA256SUMS")):
        sys.exit(f"no list-pages model at {folder}: install the pack {m['pack']} first")
    files = {n: h for n, h in sums(folder).items() if not n.endswith(".md")}
    man_path = os.path.join(a.models, "manifest.json")
    if not os.path.exists(man_path):
        sys.exit(f"no {man_path}: run `python scripts/serve.py manifest` first")
    with open(man_path, encoding="utf-8") as f:
        man = json.load(f)
    model_id = m["folder"].split("/")[-1]
    entry = {
        "active": model_id, "shadow": None, "shadow_sample": 0.0,
        "models": {model_id: {"kind": "listing", "sha256": files.pop("model.safetensors"), "files": files,
                              "base": "jhu-clsp/mmBERT-base", "source": f"scrape-ai model pack {m['pack']}",
                              "eval": m.get("scores")}}}
    if man["page_types"].get(m["page_type"]) == entry:
        print(f"{man_path}: {m['page_type']} -> {model_id} is already there (serve.py writes it): nothing to do")
        return
    man["page_types"][m["page_type"]] = entry
    tmp = man_path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(man, f, indent=1)
        f.write("\n")
    os.replace(tmp, man_path)
    print(f"{man_path}: {m['page_type']} -> {model_id} ({len(files) + 1} files)")


if __name__ == "__main__":
    main()

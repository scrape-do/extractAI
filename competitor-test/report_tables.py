"""Markdown tables for the second-run report (B, C1, C2, C3, fairness), printed from the scored data.

  python report_tables.py            (run without CT_DATA)
"""
import json
import os
import statistics
import sys

import analyze_bc as B
import ctlib
import schemas

PT = ["ecommerce_product", "real_estate_listing"]
NAMES = {"ours": "Ours", "zyte": "Zyte default", "zyte_http": "Zyte HTTP", "scrapfly": "Scrapfly", "scrapingbee": "ScrapingBee",
         "firecrawl": "Firecrawl", "scrapegraphai": "ScrapeGraphAI", "laya": "Laya alone"}


def a(c, j):
    return "-" if not j else f"{100 * c / j:.1f}%"


def acc_str(table, tr, src, pt, uids=None, fields=None):
    c, j, un = B.acc(table, tr, src, pt, uids, fields)
    return a(c, j), j, un


def part_b():
    out, table, tr = B.score("b", quiet=True)
    cold = {u for u, t in table.items() if t["item"]["phase"] == "cold"}
    held = {u for u, t in table.items() if t["item"]["phase"] == "held"}
    st = ctlib.load_json(os.path.join(B.ds_dir("b"), "sites_status.json"), {})
    active_hosts = {h for h, v in st.items() if v.get("build") == "active"}
    held_active = {u for u in held if table[u]["item"]["host"] in active_hosts}
    held_failed = held - held_active
    n_sites = len({t["item"]["host"] for t in table.values()})
    print(f"## B: {n_sites} sites, {len(cold)} cold URLs, {len(held)} held-out URLs; truth rules {out['truth_rules']}\n")
    print("| Provider | Success | Products, cold | Products, held-out | Real estate, cold | Real estate, held-out | p50 | "
          "$ per 1K (product / real estate) |")
    print("|---|---|---|---|---|---|---|---|")
    for src in B.SETS["b"]["sources"]:
        cells = []
        for pt in PT:
            for ph in (cold, held):
                s, j, un = acc_str(table, tr, src, pt, ph)
                cells.append(f"{s} ({j})")
        e = out["providers"][src]
        ms = [table[u]["row"][src]["rec"].get("ms") for u in table if src in table[u]["row"] and table[u]["row"][src]["ok"]]
        p50 = round(statistics.median([m for m in ms if m]) / 1000, 1) if ms else None
        costs = []
        for pt in PT:
            recs = [table[u]["row"][src]["rec"] for u in table if src in table[u]["row"] and table[u]["item"]["page_type"] == pt]
            if src == "ours":
                usd = sum(float(r.get("credits") or 0) for r in recs) * float(os.environ.get("CT_RATE_SCRAPEDO", "") or 0.0)
            else:
                usd = sum(float(r.get("usd") or 0) for r in recs)
            costs.append(f"${1000 * usd / max(1, len(recs)):.2f}")
        att = sum(e[ph]["attempted"] for ph in e)
        okr = sum(e[ph]["ok"] - len(e[ph]["data_from_error_page"]) for ph in e)
        print(f"| {NAMES.get(src, src)} | {okr}/{att} | {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} | {p50} s | "
              f"{' / '.join(costs)} |")
    print("\nOurs held-out, split by build outcome:")
    for name, us in (("parser (ACTIVE sites)", held_active), ("Laya (build failed)", held_failed)):
        for pt in PT:
            s, j, _ = acc_str(table, tr, "ours", pt, us)
            if j:
                print(f"  {name} {pt}: {s} of {j}")
    zs = {u for u, t in table.items() if "zyte" in t["row"]}
    print(f"\nSame subset as Zyte ({len(zs)} URLs where Zyte was called before its cap), cold+held:")
    for src in B.SETS["b"]["sources"]:
        cells = [acc_str(table, tr, src, pt, zs)[0] for pt in PT]
        print(f"  {NAMES.get(src, src):<14} products {cells[0]}  real estate {cells[1]}")
    tenth = sorted(v["minutes_tenth_to_ready"] for v in st.values() if v.get("build") == "active")
    if tenth:
        print(f"10th page to ready (ACTIVE): p50 {statistics.median(tenth):.1f} min, {tenth[0]}-{tenth[-1]}")
    print("\nWithout the definition fields (brand, sku, in_stock, original_price), products:")
    nodef = [f for f in schemas.SCORED["ecommerce_product"] if f not in B.DEF_FIELDS]
    for src in B.SETS["b"]["sources"]:
        c1, _, _ = acc_str(table, tr, src, "ecommerce_product", cold, nodef)
        c2, _, _ = acc_str(table, tr, src, "ecommerce_product", held, nodef)
        print(f"  {NAMES.get(src, src):<14} cold {c1}  held {c2}")
    print("\n| Site | Type | Build | Minutes, first request to ready | Minutes, 10th page to ready |")
    print("|---|---|---|---|---|")
    mins = []
    for h, v in st.items():
        print(f"| {h} | {'product' if v.get('page_type') == 'ecommerce_product' else 'real estate'} | {v.get('build')} | "
              f"{v.get('minutes_first_to_ready')} | {v.get('minutes_tenth_to_ready')} |")
        if v.get("build") == "active":
            mins.append(v["minutes_first_to_ready"])
    if mins:
        print(f"\nACTIVE {len(mins)} of {len(st)}; first request to ready p50 {statistics.median(mins):.1f} min "
              f"({min(mins):.1f}-{max(mins):.1f})")
    unset = sum(1 for k, (tv, _, _) in tr.items() if tv is None)
    print(f"unsettled keys (awaiting the judge): {unset}")


def part_c2():
    _, table, tr = B.score("c2", quiet=True)
    t0, tr0 = B.first_run_truth()
    uids = set(table)
    first = {"ours": "ours", "firecrawl_t": "firecrawl", "scrapegraphai_t": "scrapegraphai", "scrapingbee": "scrapingbee",
             "scrapfly_p": "scrapfly", "zyte_t": "zyte", "ours_sf": "ours"}
    print(f"\n## C2: {len(uids)} non-dev URLs, tuned (frozen) vs first run on the same URLs\n")
    print("| Provider | Products, first run | Products, C2 | Real estate, first run | Real estate, C2 |")
    print("|---|---|---|---|---|")
    for src, f0 in first.items():
        cells = []
        for pt in PT:
            c0, j0, _ = B.acc(t0, tr0, f0, pt, uids)
            c1, j1, un = B.acc(table, tr, src, pt, uids)
            cells += [f"{a(c0, j0)} ({j0})", f"{a(c1, j1)} ({j1}{', ' + str(un) + ' unsettled' if un else ''})"]
        print(f"| {src} | " + " | ".join(cells) + " |")


def part_c3():
    _, table, tr = B.score("c3", quiet=True)
    print("\n## C3: the 5 failed product sites, 3 URLs each (ours = Laya's recorded snapshot)\n")
    print("| Provider | Products | unsettled |")
    print("|---|---|---|")
    for src in B.SETS["c3"]["sources"]:
        c, j, un = B.acc(table, tr, src, "ecommerce_product")
        print(f"| {NAMES.get(src, src)} | {a(c, j)} ({j}) | {un} |")
    t0, tr0 = B.first_run_truth()
    print("\nProducts including the failed sites (first-run 66 product URLs + these 15):")
    for src in B.SETS["c3"]["sources"]:
        c0, j0, _ = B.acc(t0, tr0, src, "ecommerce_product")
        c1, j1, _ = B.acc(table, tr, src, "ecommerce_product")
        print(f"  {NAMES.get(src, src):<14} first run {a(c0, j0)} ({j0})  +failed sites {a(c0 + c1, j0 + j1)} ({j0 + j1})")


if __name__ == "__main__":
    if os.environ.get("CT_DATA"):
        sys.exit("run without CT_DATA")
    want = sys.argv[1:] or ["b", "c2", "c3"]
    for w in want:
        {"b": part_b, "c2": part_c2, "c3": part_c3}[w]()

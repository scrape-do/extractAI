"""A model's own serving line from its two fit tables, by the written rule and no judgement.

  ROUND=<round folder> python decision_bench/round/fit_choose.py <model name>     -> prints TAKE=... TABLE=...

Reads <round>/fit_dial_<name>.json and fit_table_<name>.json (fit_dial.py, fit_table.py; design sets only). The rule
is the one of the round-v11 report, section 5, started from the line fitted there for v11 seed 2 (START below):

  dial (LAYA_TAKE_MIN: old price, rating, review count), as served ("both readers"):
    - down: the threshold moves to the next lower grid value while the band it adds holds at least one right value
      and no wrong value and no value on a page that shows none (more right values and not more fill-ins);
    - otherwise up: it moves past every band, counted upwards from where it stands, that holds no right value, as
      long as that drops at least one wrong value or fill-in (a setting that adds fill-ins without adding a right
      value is dropped). It stops under the first band that holds a right value.
  table (LAYA_DATA_STANDS: price, in stock, brand): the standing setting stays unless another setting (a grid value
    or "off") nets strictly more right values; then the lowest grid value with the best net, or "off" when no grid
    value reaches it.

Checked against the line chosen by hand for v13 seed 2 (original_price=0.2,rating=0.5,review_count=0.1 and
in_stock=0.9,brand=0.5): `fit_choose.py --check`. For v11 seed 2 itself the rule gives rating=0.5 where the hand
choice of 14 Dec stopped at 0.3 (the band from 0.3 to 0.5 holds no right value and 3 fill-ins); its line stays the
one fixed that day, the check prints the difference and does not fail on it.
"""
import json
import os
import sys

RUN = os.environ.get("SCRAPE_AI_RUN") or os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data", "run")   # the run folder (SCRAPE_AI_RUN), else <repo>/data/run (git-ignored)
GRID = [0.05, 0.1, 0.2, 0.3, 0.5]
START_TAKE = {"original_price": 0.1, "rating": 0.3, "review_count": 0.1}
START_TABLE = {"price": None, "in_stock": 0.9, "brand": 0.6}     # None = the field is not in the table ("off")
TABLE_GRID = [0.5, 0.6, 0.7, 0.8, 0.9]


def band(dial, f, lo):
    d = dial.get(f"m1/{f}/{lo:g}") or dial.get(f"m1/{f}/{lo}") or {}
    return d.get("right", 0), d.get("wrong", 0) + d.get("none shown", 0)


def take_for(dial, f, start):
    i = GRID.index(start)
    j = i
    while j > 0:                                   # down: the band [GRID[j-1], GRID[j]) joins
        right, fill = band(dial, f, GRID[j - 1])
        if right > 0 and fill == 0:
            j -= 1
        else:
            break
    if j != i:
        return GRID[j]
    best, dropped = i, 0                           # up: the band [GRID[k], GRID[k+1]) leaves
    for k in range(i, len(GRID) - 1):
        right, fill = band(dial, f, GRID[k])
        if right > 0:
            break
        dropped += fill
        if fill > 0:
            best = k + 1
    return GRID[best]


def table_for(tab, f, start):
    net = {t: tab[f][str(t)]["gain"] - tab[f][str(t)]["loss"] for t in TABLE_GRID}
    cur = 0 if start is None else net[start]
    top = max(max(net.values()), 0)
    if top <= cur:
        return start
    for t in TABLE_GRID:
        if net[t] == top:
            return t
    return None


def choose(rnd, name):
    dial = json.load(open(f"{rnd}/fit_dial_{name}.json", encoding="utf-8"))
    tab = json.load(open(f"{rnd}/fit_table_{name}.json", encoding="utf-8"))
    take = {f: take_for(dial, f, s) for f, s in START_TAKE.items()}
    table = {f: table_for(tab, f, s) for f, s in START_TABLE.items()}
    return (",".join(f"{f}={v:g}" for f, v in take.items()),
            ",".join(f"{f}={v:g}" for f, v in table.items() if v is not None))


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        want = {(os.path.join(RUN, "training", "2026-12-product-v11"), "v11-s2"): ("original_price=0.1,rating=0.3,review_count=0.1", "in_stock=0.9,brand=0.6"),
                (os.path.join(RUN, "training", "2026-12-product-v12"), "v13-s2"): ("original_price=0.2,rating=0.5,review_count=0.1", "in_stock=0.9,brand=0.5")}
        known = {"v11-s2": ("original_price=0.1,rating=0.5,review_count=0.1", "in_stock=0.9,brand=0.6")}
        bad = 0
        for (rnd, name), exp in want.items():
            got = choose(rnd, name)
            if got == exp:
                print(name, "ok")
            elif known.get(name) == got:
                print(name, f"known difference: rule {got}, by hand {exp}")
            else:
                print(name, f"DIFFERS: got {got}, by hand {exp}")
                bad += 1
        sys.exit(1 if bad else 0)
    rnd = os.environ.get("ROUND", os.path.join(RUN, "training", "2026-12-product-v12"))
    take, table = choose(rnd, sys.argv[1])
    print(f"TAKE={take} TABLE={table}")

"""Approach E1 (reference, eval only): the autoparser way. An agent writes a list parser spec (container/item/field XPaths)
for each site from a *learning page* (another query or category of the same site), never seeing the eval page or its
gold; the spec then runs on the eval page. Specs: OUT/e_specs/<learn_pid>.json; learning pages: OUT/learn_pages.
Specs written by an AI model are an upper-bound reference and never training data.
"""
import os

import common as C
from spec import run_spec

SPECS = os.path.join(C.OUT, "e_specs")


def spec_for_eval():
    m = {}
    d = os.path.join(C.OUT, "learn_pages")
    if not os.path.isdir(d):
        return m
    for f in os.listdir(d):
        if f.endswith(".json") and not f.startswith("_"):
            meta = C.jload(os.path.join(d, f))
            sp = os.path.join(SPECS, f[:-5] + ".json")
            if meta.get("eval_pid") and os.path.exists(sp):
                m[meta["eval_pid"]] = sp
    return m


def make(a):
    specs = spec_for_eval()

    def run(raw, url, entity, doc):
        # the eval page id is not passed to approaches; find it by URL
        pid = C.page_id(url)
        sp = specs.get(pid)
        if not sp:
            return {"entity": entity, "lists": [], "pagination": {}, "e_spec": None}
        spec = C.jload(sp)
        if spec.get("unusable"):
            return {"entity": entity, "lists": [], "pagination": {}, "e_spec": "unusable"}
        out = run_spec(doc, spec, url)
        out["e_spec"] = os.path.basename(sp)
        return out
    return run

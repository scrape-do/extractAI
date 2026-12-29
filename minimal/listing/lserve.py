"""Listing pages (search, category, results): one page -> every list on it, by one of two engines.

  rules        the rule system: repeated-card groups ranked by a 27-weight scorecard, the page's own data when the DOM
               confirms it, entry / ad / ad-block rules, fields. No model, CPU only. (Research name P2-D2-R.)
  rules+laya   the same rules, then Laya-listing reads the page with the rules' views in its input and decides per card:
               an entry or not, an ad or not, the first and last entry. The rules' list is changed only where Laya is
               sure (the thresholds of decode.json), the types are Laya's. A second reading with the rules' views hidden
               feeds the page confidence (sure / likely / flagged; gate.json).

A model folder (models/listing_page/<model_id>/, built by tools/package_listing.py):
  model.safetensors, rl_agent_config.json, encoder/, tokenizer/   the Laya-listing checkpoint (laya.train.load_checkpoint)
  fnet.safetensors      the measurements net (a card's numbers only; its opinion is one of Laya's inputs)
  scorecard.json        the scorecard whose view goes into Laya's input; ranker.json: the rules engine's scorecard
  decode.json           {"P": decode settings, "adrule_front": bool}        gate.json: the confidence gate
  model_card.json, smoke.html, smoke.json

This module is the serving path. It mirrors the research path (ll_final.run: record -> blocks -> pool -> cards ->
decode -> gate -> fields) for one page held in memory, and calls the copied research functions unchanged. The page
loop of the research code (ll_run.infer) is batched over many stored pages with a disk cache and worker processes;
_infer below is that loop for one page. Phone numbers and e-mail addresses are masked in everything a model reads
(ll_run._mask -> ll_feat.mask_pii), and contact blocks are left out of the card texts (ll_feat.contact_ids).
"""
import json
import os
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (HERE, os.path.join(os.path.dirname(HERE), "engine")):  # flat imports, as in the research folder; candidates.py
    if _p not in sys.path:
        sys.path.insert(0, _p)

import common as C  # noqa: E402
import ll_feat  # noqa: E402
import ll_final  # noqa: E402
import ll_gate as GT  # noqa: E402
import ll_model as M  # noqa: E402
import ll_run as R  # noqa: E402
import ll_sel as SEL  # noqa: E402
import p2  # noqa: E402
import rank  # noqa: E402

ENGINES = ("rules", "rules+laya")
ENTITIES = ("product", "listing", "job", "article", "serp", "generic")
RULE_FILES = ("ranker.json", "scorecard.json", "decode.json", "gate.json", "fnet.safetensors")
LAYA_FILES = ("model.safetensors", "rl_agent_config.json")


class ListingError(RuntimeError):
    pass


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _fnet(path):
    """The measurements net as ll_run.net_probs reads it: (net, mu, sd). Layers as ll_run.fnet_load builds them."""
    import torch
    from safetensors.torch import load_file
    t = load_file(path)
    mu, sd = t.pop("mu"), t.pop("sd")
    net = torch.nn.Sequential(torch.nn.Linear(mu.shape[0], 96), torch.nn.GELU(), torch.nn.Dropout(0.1), torch.nn.Linear(96, 96),
                              torch.nn.GELU(), torch.nn.Linear(96, 3))
    net.load_state_dict(t)
    net.eval()
    return net, mu, sd


class ListingModel:
    """One listing model folder, loaded. parse() is not re-entrant: the caller holds one lock per process around it
    (the copied code keeps the scorecard and the input format in module globals, installed at the start of a parse)."""

    def __init__(self, folder):
        self.folder = folder
        self.laya = None            # (model, tokenizer, device, amp) when Laya-listing is loaded
        self.laya_error = None      # why it is not loaded
        self.device = None
        self.card = {}

    def load(self, device="auto", want_laya=True, budget=24000):
        """Rules files always; the Laya checkpoint when want_laya (a failure is kept in laya_error, the rules serve)."""
        for f in RULE_FILES:
            if not os.path.exists(os.path.join(self.folder, f)):
                raise FileNotFoundError(f"listing model folder {self.folder} has no {f}")
        self.decode = C.jload(os.path.join(self.folder, "decode.json"))
        self.P = self.decode["P"]
        self.adrule_front = bool(self.decode.get("adrule_front"))
        self.gate = C.jload(os.path.join(self.folder, "gate.json"))
        self.card = C.jload(os.path.join(self.folder, "model_card.json"), {}) or {}
        self.scorecard = rank.load(os.path.join(self.folder, "scorecard.json"))
        # the rules engine exactly as the research run.py loads P2-D2-R: its own scorecard, the page's data list when
        # the DOM confirms it, no validity model, no type model
        self.rules = p2.make(validity=False, ranker=os.path.join(self.folder, "ranker.json"), d_lists=True)
        self.net = _fnet(os.path.join(self.folder, "fnet.safetensors"))
        self.budget = int(budget)
        if not want_laya:
            self.laya_error = "not loaded: the listing engine setting is 'rules'"
            return self
        try:
            for f in LAYA_FILES:
                if not os.path.exists(os.path.join(self.folder, f)):
                    raise FileNotFoundError(f"no {f} in the model folder")
            import torch
            import laya.train as LT
            dev = torch.device("cuda" if device == "auto" and torch.cuda.is_available() else "cpu" if device == "auto" else device)
            if dev.type == "cuda" and not torch.cuda.is_available():
                raise RuntimeError("CUDA asked for but torch sees no GPU")
            model, tok, _cfg = LT.load_checkpoint(self.folder)
            model.to(dev).eval()
            self.laya = (model, tok, dev, dev.type == "cuda")  # fp16 autocast on a GPU (as trained and tested), fp32 on CPU
            self.device = str(dev)
        except Exception as e:  # out of memory, missing weights, no torch: the rules engine still serves
            self.laya, self.laya_error = None, f"{type(e).__name__}: {e}"[:300]
        return self

    def unload(self):
        self.laya = None

    def engines(self):
        return ["rules"] + (["rules+laya"] if self.laya is not None else [])

    # ---------------------------------------------------------------- the two engines

    def parse(self, raw, url, entity="generic", engine=None, confidence=True, fwd_lock=None):
        """-> {"engine", "confidence": sure|likely|flagged|unrated, "gate": {...}|None, "out": research-format output
        (lists with lids), "cards": {lid: [p organic, p ad, p not]}, "src", "ms": {...}}"""
        if entity not in ENTITIES:
            raise ListingError(f"entity must be one of {list(ENTITIES)}")
        engine = engine or self.engines()[-1]
        if engine not in ENGINES:
            raise ListingError(f"engine must be one of {list(ENGINES)}")
        if engine == "rules+laya" and self.laya is None:
            raise ListingError(f"the rules+laya engine is not available: {self.laya_error}")
        if not isinstance(raw, str):
            raise ListingError("the page must be a string")
        # line ends as the research code read its stored pages (text mode): CR LF and CR become LF
        raw = raw.replace("\r\n", "\n").replace("\r", "\n")
        t0 = time.perf_counter()
        if engine == "rules":
            doc = C.parse_doc(raw)
            out = self.rules(raw, url, entity, doc)
            return {"engine": "rules", "confidence": "unrated", "gate": None, "out": out, "cards": {}, "src": "rules",
                    "ms": {"total": round((time.perf_counter() - t0) * 1000), "model": 0}}
        return self._laya(raw, url, entity, confidence, fwd_lock or _NoLock(), t0)

    def _predict(self, rows, fwd_lock, clock):
        model, tok, dev, amp = self.laya
        t = time.perf_counter()
        with fwd_lock:
            out = M.predict(model, tok, rows, R.MAX_LEN, dev, budget=self.budget, amp=amp)
        clock[0] += time.perf_counter() - t
        return out

    def _infer(self, rec, pools, fwd_lock, clock, hide=False, tau_part=0.5):
        """ll_run.infer for one page record: the blocks sequence, the card pool around Laya's blocks, the card windows.
        pools: this request's on-demand pools by key (the research code caches them on disk between the two readings)."""
        grow = R.group_row(rec, labels=False, hide=hide)
        pr = self._predict([grow], fwd_lock, clock)[0]
        use = grow["meta"]["use"]
        q1 = pr[0] or [1.0] + [0.0] * len(use)
        best = max(range(len(use)), key=lambda i: q1[i])
        k, lv = rec["q1_opts"][use[best]]
        roles = pr[1:]
        gi = rec["groups"][k]["gi"]
        parts = [g["gi"] for j, g in enumerate(rec["groups"]) if j != k and j < len(roles) and roles[j] and roles[j][0] >= tau_part]
        seeds = [gi] + parts
        o = {"q1": q1[:-1], "p_none": q1[-1], "use": use, "pick": [k, lv], "roles": roles, "seeds": seeds, "level": lv}
        key = R.pool_key(seeds, lv)
        hit = next((p for p in rec["pools"].values() if "seeds" in p and R.pool_key(p["seeds"], p.get("level")) == key), None)
        if hit is None:
            if key not in pools:
                try:
                    _, res = ll_feat.pools_on_demand((rec["pid"], rec["sub"], None, None, [(seeds, lv)]))
                    pool = res.get(key)
                except Exception:  # noqa  (as the research worker: a failed pool falls back to the scorecard's pool)
                    pool = None
                if pool is not None:
                    pools[key] = json.loads(json.dumps(pool))
            hit = pools.get(key) or rec["pools"].get("sc1") or {"cards": [], "base": [], "seeds": seeds, "common": ""}
        o["pool"] = json.loads(json.dumps(hit))  # a private copy: probabilities are written into it
        cards = o["pool"]["cards"]
        npr = R.net_probs(self.net, cards)
        if npr:
            for c, x in zip(cards, npr):
                c["n"] = [round(x[0] + x[1], 5), round(x[1], 5)]
        rows = R.card_rows(rec, o["pool"], labels=False, net=self.net, hide_p=1.0 if hide else 0.0)
        for row, pr in zip(rows, self._predict(rows, fwd_lock, clock)):
            a, b, s = row["meta"]["a"], row["meta"]["b"], row["meta"]["s"]
            nw = b - a
            for j in range(a, b):
                if s <= j < s + R.W and pr[j - a]:
                    cards[j]["p"] = [round(x, 5) for x in pr[j - a]]
                    cards[j]["pf"] = round(pr[nw][j - a], 5) if pr[nw] else 0.0
                    cards[j]["pl"] = round(pr[nw + 1][j - a], 5) if pr[nw + 1] else 0.0
        for c in cards:
            c.setdefault("p", [0.0, 0.0, 1.0])
            c.setdefault("pf", 0.0)
            c.setdefault("pl", 0.0)
        return o

    def _laya(self, raw, url, entity, confidence, fwd_lock, t0):
        pid = "req-" + uuid.uuid4().hex
        C.MEM[pid] = (raw, {"url": url, "entity": entity})
        clock = [0.0]
        try:
            ll_feat._SC = self.scorecard            # this model's scorecard and input format (module globals of the copied code)
            R.ADRULE_FRONT = self.adrule_front
            rec = ll_feat.build(pid, "mem", gold=None, want_pools=("sc1",))
            rec = json.loads(json.dumps(rec))       # as the research path reads its records: from JSON
            nc = len(self.gate["checks"])
            none = {"votes": 0, "level": "flagged", "flagged": True, "confidence": 0.0, "failed": list(self.gate["checks"])}
            if not rec.get("groups"):               # no repeated-card group on the page: an empty answer, flagged
                main, blocks, gate, o, src = [], [], none, None, None
            else:
                pools = {}
                o = self._infer(rec, pools, fwd_lock, clock)
                oh = self._infer(rec, pools, fwd_lock, clock, hide=True) if confidence else None
                dec = SEL.decode2(rec, o, self.P)
                main = [(l, t) for l, t, _ in dec["main"]]
                blocks = ll_final._blocks(rec, o, self.P, {l for l, _ in main})
                src = dec.get("src")
                gate = None
                if confidence:
                    hints = GT.count_hints(pid, rec["sub"], rec.get("root"), rec["url"])
                    gate = GT.apply(self.gate, GT.signals(rec, o, oh, dec, hints))
            extra = {"src": src}
            if gate is not None:
                extra.update(confidence=gate["confidence"])
            ll_final._OUT.value = None
            ll_final._write(("mem", pid, "rules+laya", main, blocks, extra))
            out = ll_final._OUT.value
            if out is None or out.get("error"):
                raise ListingError("the page's lists could not be written: " + str((out or {}).get("error")))
            cards = {c["lid"]: c["p"] for c in (o["pool"]["cards"] if o else [])}
            g = None if gate is None else {"level": gate["level"], "value": gate["confidence"], "checks_passed": gate["votes"],
                                           "checks_total": nc, "failed": gate["failed"]}
            return {"engine": "rules+laya", "confidence": gate["level"] if gate else "unrated", "gate": g, "out": out, "cards": cards,
                    "src": src, "ms": {"total": round((time.perf_counter() - t0) * 1000), "model": round(clock[0] * 1000)}}
        finally:
            C.MEM.pop(pid, None)


def contract(res, include_lids=False):
    """The served listing contract from a parse result: lists with role and container, items with position, type,
    confidence and fields. `lid` (the element's preorder index in the parsed page) only when asked for."""
    cards = res.get("cards") or {}
    lists = []
    for L in res["out"].get("lists") or []:
        cont = L.get("container") or {}
        items = []
        for it in L.get("items") or []:
            p = cards.get(it.get("lid")) if L.get("role") == "main" else None
            if p is not None:   # Laya read this card: its entry probability, and how sure the type is
                pe = p[0] + p[1]
                pa = p[1] / max(1e-6, pe)
                conf, tconf = round(pe, 3), round(pa if it.get("type") == "sponsored" else 1 - pa, 3)
            else:               # the rules' answer: no entry probability; the rules' own type confidence when they give one
                conf, tconf = None, it.get("type_conf")
            x = {"position": it.get("position"), "type": it.get("type"), "confidence": conf, "type_confidence": tconf,
                 "fields": it.get("fields") or {}}
            if it.get("type_evidence"):
                x["evidence"] = it["type_evidence"]
            if include_lids:
                x["lid"] = it.get("lid")
            items.append(x)
        c = {"xpath": cont.get("xpath")}
        if include_lids:
            c["lid"] = cont.get("lid")
        lists.append({"role": L.get("role"), "container": c, "confidence": L.get("confidence"), "items": items})
    return {"entity": res["out"].get("entity"), "lists": lists, "pagination": res["out"].get("pagination") or {}}


def smoke_check(model, folder=None, fwd_lock=None):
    """Parse the model folder's made-up listing page with every engine that is loaded and compare with smoke.json.
    -> {"ok", "why", "engines": {engine: {...}}}. expect: main_entries, sponsored_in_main (the ads inside the results),
    first_title, last_title, not_entries (texts that must not be an entry, e.g. a promo tile)."""
    folder = folder or model.folder
    case = C.jload(os.path.join(folder, "smoke.json"))
    if not case:
        return {"ok": None, "why": "no smoke.json in the model folder: load accepted without a smoke parse"}
    with open(os.path.join(folder, case["html_file"]), encoding="utf-8") as f:
        html = f.read()
    exp, res, why = case.get("expect") or {}, {}, []
    for eng in model.engines():
        t0 = time.perf_counter()
        try:
            r = model.parse(html, case["url"], case.get("entity", "generic"), engine=eng, fwd_lock=fwd_lock)
        except Exception as e:  # noqa
            res[eng] = {"ok": False, "why": f"{type(e).__name__}: {e}"[:200]}
            why.append(f"{eng}: parse failed")
            continue
        main = next((L for L in r["out"].get("lists") or [] if L.get("role") == "main"), {"items": []})
        titles = [(it.get("fields") or {}).get("title") or "" for it in main["items"]]
        got = {"main_entries": len(main["items"]), "sponsored_in_main": sum(1 for it in main["items"] if it.get("type") == "sponsored"),
               "first_title": titles[0] if titles else None, "last_title": titles[-1] if titles else None}
        bad = [k for k in ("main_entries", "sponsored_in_main", "first_title", "last_title") if k in exp and exp[k] != got[k]]
        bad += [f"entry {t!r}" for t in exp.get("not_entries") or [] if any(t.lower() in x.lower() for x in titles)]
        res[eng] = {"ok": not bad, "ms": round((time.perf_counter() - t0) * 1000), "confidence": r["confidence"], **got}
        if bad:
            res[eng]["why"] = "differs from smoke.json: " + ", ".join(bad)
            why.append(f"{eng}: {res[eng]['why']}")
    return {"ok": not why, "why": "; ".join(why) or None, "engines": res}

"""List parser spec -> contract output. Used for the eval gold (spec written on the page, checked on a screenshot) and for
approach E (an agent-written spec from other pages of the same site, run on the eval page).

Spec:
{"entity": "product|listing|job|article|serp|generic",
 "lists": [{"role": "main|sponsored|recommendations|navigation|other",
            "item_xpath": "absolute XPath selecting every item element, in page order",
            "exclude_xpath": "optional XPath relative to an item; items where it matches are dropped",
            "default_type": "organic",
            "type_rules": [{"type": "sponsored|other", "xpath": "relative XPath; first rule that matches sets the type"}],
            "fields": {"<field>": {"xpath": "relative XPath (element, @attr or text())", "attr": null, "regex": null,
                                   "join": false}}}],
 "pagination": {"next_xpath": "...", "attr": "href", "total_xpath": "...", "total_regex": "..."},
 "overrides": {"<lid>": {"type": "...", "drop": true, "fields": {"<field>": "value or null"}}},   (gold only)
 "add_items": [{"list": 0, "lid": 123, "type": "organic", "fields": {...}}]}                       (gold only)
"""
import re

from common import lid, ws, canon_url
from dom import value_of, lca, xpath_of
import norm


def _first_value(item, fdef, base):
    xp = fdef.get("xpath")
    if not xp:
        return None
    try:
        nodes = item.xpath(xp)
    except Exception:
        return None
    if isinstance(nodes, (str, float, int)):
        nodes = [str(nodes)]
    vals = []
    for n in nodes:
        v = value_of(n, fdef.get("attr"), base)
        if v:
            vals.append(v)
            if not fdef.get("join"):
                break
    if not vals:
        return None
    v = " ".join(vals) if fdef.get("join") else vals[0]
    if fdef.get("regex"):
        m = re.search(fdef["regex"], v, re.S)
        if not m:
            return None
        v = ws(m.group(1) if m.groups() else m.group(0))
    return v


def _field_nodes(item, fdef):
    xp = fdef.get("xpath")
    try:
        nodes = item.xpath(xp) if xp else []
    except Exception:
        return []
    out = []
    for n in nodes if isinstance(nodes, list) else []:
        e = n.getparent() if isinstance(n, str) and hasattr(n, "getparent") else n
        if hasattr(e, "tag") and isinstance(e.tag, str):
            out.append(lid(e))
        if not fdef.get("join"):
            break
    return out


def run_spec(doc, spec, url, keep_nodes=False):
    out = {"entity": spec.get("entity", "generic"), "lists": [], "pagination": {}}
    lid_map = None
    overrides = spec.get("overrides") or {}
    for li, lst in enumerate(spec.get("lists", [])):
        try:
            els = [e for e in doc.xpath(lst["item_xpath"]) if hasattr(e, "tag") and isinstance(e.tag, str)]
        except Exception as e:  # noqa
            els = []
        if lst.get("exclude_xpath"):
            els = [e for e in els if not e.xpath(lst["exclude_xpath"])]
        seen, uniq = set(), []
        for e in els:  # an XPath with // can select nested matches: keep the outermost, in document order
            if any(id(a) in seen for a in e.iterancestors()):
                continue
            seen.add(id(e))
            uniq.append(e)
        items = []
        for e in uniq:
            ov = overrides.get(str(lid(e)), {})
            if ov.get("drop"):
                continue
            t = lst.get("default_type", "organic")
            for r in lst.get("type_rules", []):
                try:
                    if e.xpath(r["xpath"]):
                        t = r["type"]
                        break
                except Exception:
                    pass
            t = ov.get("type", t)
            fields, nodes = {}, {}
            for fname, fdef in (lst.get("fields") or {}).items():
                v = _first_value(e, fdef, url)
                if v is not None:
                    fields[fname] = v
                if keep_nodes:
                    nodes[fname] = _field_nodes(e, fdef)
            for fname, v in (ov.get("fields") or {}).items():
                if v is None:
                    fields.pop(fname, None)
                else:
                    fields[fname] = v
            it = {"lid": lid(e), "type": t, "fields": fields}
            if keep_nodes:
                it["field_nodes"] = nodes
            items.append(it)
        out["lists"].append({"role": lst.get("role", "main"), "items": items, "_els": uniq})
    if spec.get("add_items"):
        if lid_map is None:
            from common import by_lid
            lid_map = by_lid(doc)
        for add in spec["add_items"]:
            L = out["lists"][add.get("list", 0)]
            L["items"].append({"lid": add["lid"], "type": add.get("type", "organic"), "fields": add.get("fields", {})})
            if add["lid"] in lid_map:
                L["_els"].append(lid_map[add["lid"]])
            L["items"].sort(key=lambda it: it["lid"])  # lids are preorder: sorting by lid = document order
    for L in out["lists"]:
        els = L.pop("_els")
        c = lca(els) if len(els) > 1 else (els[0].getparent() if els else None)
        L["container"] = {"lid": lid(c), "xpath": xpath_of(c)} if c is not None else None
        for i, it in enumerate(L["items"], 1):
            it["position"] = i
    pg = spec.get("pagination") or {}
    if pg.get("next_xpath"):
        try:
            n = doc.xpath(pg["next_xpath"])
            if n:
                v = value_of(n[0], pg.get("attr", "href"), url)
                out["pagination"]["next_url"] = canon_url(v, url) if v else None
        except Exception:
            pass
    if pg.get("total_xpath"):
        try:
            n = doc.xpath(pg["total_xpath"])
            if n:
                v = value_of(n[0], None, url)
                m = re.search(pg.get("total_regex") or r"([\d.,]+)", v or "")
                out["pagination"]["total_results"] = norm.normalize("review_count", m.group(1)) if m else None
        except Exception:
            pass
    return out

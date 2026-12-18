"""The 27-weight scorecard over a candidate group's measurements (a linear score; rank.load reads the weights file).
Copied by tools/listing_sync.py from scrape-ai/listing/rank.py: only the definitions the serving path needs, each
character for character and in source order (3 kept; left out: same_item, page_rows, train).
"""
import numpy as np

import common as C


KEYS = ["log_n", "mean_len", "cv_len", "link_frac", "links_per_item", "distinct_href", "img_frac", "head_frac", "price_frac",
        "ad_frac", "struct_sim", "depth", "first_pos", "g2", "total_text", "role_words", "neg_words", "in_nav", "in_aside",
        "head_reco", "head_ad", "short_items"]


def vec(f):
    x = [float(f.get(k, 0.0)) for k in KEYS]
    x += [x[0] * x[8], x[0] * x[1], x[10] * x[0], float(f.get("links_per_item", 0) > 0.6)]
    return np.array(x + [1.0])


def load(path):
    m = C.jload(path)
    w, mu, sd = np.array(m["w"]), np.array(m["mu"]), np.array(m["sd"])
    return lambda f: float(((vec(f) - mu) / sd) @ w)

import sys
sys.path.insert(0, "decision_bench")
import relabel_look as L
N = "none of these"
STRIP = "4.8 | trust-strip · 4.8 from 2,000 customers"
full = [   # the full form (kept for the record): name, field, options, taught, product, shop, expected new label
 ("1 product figure offered as page data, strip taught", "rating", {"c0": "4.5 [page data] | printed on the page", "c1": STRIP, "none": N}, "c1", 4.5, 4.8, "c0"),
 ("2 no product figure, strip taught, no page data", "rating", {"c1": STRIP, "none": N}, "c1", None, 4.8, "none"),
 ("2c no product figure, no shop verdict, strip taught", "rating", {"c1": STRIP, "none": N}, "c1", None, None, "none"),
 ("3 no product figure, strip taught, page data differs from shop", "rating", {"c0": "4.6 [page data, NOT printed] | the page does not show this value", "c1": STRIP, "none": N}, "c1", None, 4.8, "c0"),
 ("4 page data holds the shop's figure", "rating", {"c0": "4.8 [page data too] | strip · 4.8 from 2,000", "none": N}, "c0", None, 4.8, "none"),
 ("5 none taught, nothing shown", "rating", {"c1": STRIP, "none": N}, "none", None, 4.8, None),
 ("7 product has no reviews, none taught, stated zero offered", "review_count", {"c1": "0 | the page says: no reviews", "none": N}, "none", 0, None, "c1"),
 ("8 product count offered, none taught", "review_count", {"c0": "12 | rating-count · 12 reviews", "none": N}, "none", 12, None, "c0"),
 ("9 product figure not offered, strip taught", "rating", {"c1": STRIP, "none": N}, "c1", 4.5, 4.8, "none"),
 ("9c product figure not offered, no shop verdict", "rating", {"c1": STRIP, "none": N}, "c1", 4.5, None, "none"),
 ("10 product figure not offered, page data taught", "rating", {"c0": "4.6 [page data] | printed on the page", "none": N}, "c0", 4.5, None, None),
 ("11 product and shop figure equal, taught", "rating", {"c1": "4.8 | product-rating · 4.8 (12)", "none": N}, "c1", 4.8, 4.8, None),
 ("12 stated zero taught, look says null", "review_count", {"c0": "0 | reviews_tab · Reviews (0)", "none": N}, "c0", None, None, None),
 ("13 product has no reviews, a figure taught", "review_count", {"c0": "3137 | aes-srating · 3,137 reviews", "none": N}, "c0", 0, 3137, "none"),
 ("14 strip count taught, product count in page data", "review_count", {"c0": "174171 | strip · 174,171 reviews", "c1": "38 [page data, NOT printed] | the page does not show this value", "none": N}, "c0", 38, 174171, "c1"),
]
shop = [   # the shop-detector form: only the look's "this is the shop's figure" moves a label
 ("s1 strip taught, the look calls 4.8 the shop's, product figure in page data", "rating", {"c0": "4.5 [page data] | printed on the page", "c1": STRIP, "none": N}, "c1", 4.5, 4.8, "c0"),
 ("s2 strip taught, the look calls it the shop's, nothing else", "rating", {"c1": STRIP, "none": N}, "c1", None, 4.8, "none"),
 ("s3 strip taught, no shop verdict", "rating", {"c1": STRIP, "none": N}, "c1", None, None, None),
 ("s4 page data holds the shop's figure", "rating", {"c0": "4.8 [page data too] | strip · 4.8 from 2,000", "none": N}, "c0", None, 4.8, "none"),
 ("s5 none taught", "rating", {"c1": STRIP, "none": N}, "none", None, 4.8, None),
 ("s6 product 5 from its own stars, shop 4.99: not the same figure", "rating", {"c0": "5 [page data too] | stars · 5 stars: 12 (100%)", "none": N}, "c0", None, 4.99, None),
 ("s7 product and shop figure equal", "rating", {"c1": "4.8 | product-rating · 4.8 (12)", "none": N}, "c1", 4.8, 4.8, None),
 ("s8 none taught, the look gives a product figure that is offered: not added", "review_count", {"c0": "12 | rating-count · 12 reviews", "none": N}, "none", 12, None, None),
 ("s9 another figure taught, the look gives a product figure that is offered, no shop verdict: not moved", "rating", {"c0": "4.5 | product-rating · 4.5 (12)", "c1": STRIP, "none": N}, "c1", 4.5, None, None),
 ("s10 strip count taught and called the shop's, product count in page data", "review_count", {"c0": "174171 | strip · 174,171 reviews", "c1": "38 [page data, NOT printed] | the page does not show this value", "none": N}, "c0", 38, 174171, "c1"),
 ("s11 a stated zero is never touched", "review_count", {"c0": "0 | reviews_tab · Reviews (0)", "none": N}, "c0", None, 0, None),
 ("s12 the only page data is the shop's figure too", "rating", {"c0": "4.8 [page data, NOT printed] | the page does not show this value", "c1": STRIP, "none": N}, "c1", None, 4.8, "none"),
]
cases = [(n + " [full]", *r) for n, *r in full] + shop
bad = 0
for name, f, crit, exp, prod, shop, want in cases:
    mode = "full" if name.endswith("[full]") else "shop"
    got, why = L.decide(f, crit, exp, prod, shop, mode)
    ok = got == want
    bad += not ok
    print(("ok  " if ok else "FAIL"), name, "->", got, "|", why)
print("FAILED" if bad else "ALL-OK", bad)

"""Tests of listing/reviews.py (the reviews reader behind LISTING_REVIEWS=1). Run from the repo root:
    .venv/Scripts/python.exe -I -X utf8 -m unittest listing.tests.test_reviews -v
or  .venv/Scripts/python.exe -I -X utf8 listing/tests/test_reviews.py
The page below is made up (no real person); it carries three marked-up reviews that it also shows, in a block of
review cards among other repeated blocks."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import common as C  # noqa: E402,F401  (puts ai/ on sys.path)
import reviews as RV  # noqa: E402

REVIEWS = [
    ("Alex P.", 5, "2026-03-02", "Great kettle, boils fast and the handle stays cool. I use it every morning and it still looks new."),
    ("Sam K.", 4, "2026-02-14", "Good value for the price. The lid is a bit stiff at first but it loosens up after a week of use."),
    ("Jo R.", 2, "2026-01-20", "Started leaking after two months. Customer service replaced it, but I expected more from this brand."),
]


def page(markup=True):
    ld = {"@context": "https://schema.org", "@type": "Product", "name": "Steel Kettle 1.7 l",
          "review": [{"@type": "Review", "author": {"@type": "Person", "name": a}, "datePublished": d,
                      "reviewRating": {"@type": "Rating", "ratingValue": r, "bestRating": 5}, "reviewBody": t} for a, r, d, t in REVIEWS]}
    cards = "".join(
        f'<div class="review-card"><div class="review-head"><span class="review-author">{a}</span>'
        f'<time datetime="{d}">{d}</time><span class="stars" aria-label="{r} out of 5 stars"></span></div>'
        f'<p class="review-text">{t}</p><button class="helpful">Helpful</button></div>' for a, r, d, t in REVIEWS)
    related = "".join(f'<li class="product-tile"><a href="/p/{i}">Kettle model {i}</a><span class="price">€ {19 + i},99</span></li>' for i in range(8))
    nav = "".join(f'<li class="nav-item"><a href="/c/{i}">Category {i}</a></li>' for i in range(10))
    script = f'<script type="application/ld+json">{json.dumps(ld)}</script>' if markup else ""
    return (f'<html><head><title>Steel Kettle</title>{script}</head><body><nav><ul>{nav}</ul></nav>'
            f'<main><h1>Steel Kettle 1.7 l</h1><p class="price">€ 39,99</p>'
            f'<section class="reviews"><h2>Customer reviews</h2>{cards}</section>'
            f'<section class="related"><h2>You may also like</h2><ul>{related}</ul></section></main></body></html>')


class TestReviews(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.pop("LISTING_REVIEWS", None)

    def tearDown(self):
        if self._env is not None:
            os.environ["LISTING_REVIEWS"] = self._env
        else:
            os.environ.pop("LISTING_REVIEWS", None)

    def test_off_by_default(self):
        self.assertFalse(RV.enabled())
        self.assertIsNone(RV.serve_reviews(page(), "https://shop.example/kettle"))

    def test_served_reads_the_markup_the_page_shows(self):
        os.environ["LISTING_REVIEWS"] = "1"
        out = RV.serve_reviews(page(), "https://shop.example/kettle")
        self.assertEqual(out["source"], "markup")
        self.assertEqual([r["author"] for r in out["reviews"]], [a for a, _, _, _ in REVIEWS])
        self.assertEqual([str(r["rating"]) for r in out["reviews"]], [str(r) for _, r, _, _ in REVIEWS])

    def test_model_reads_the_page_without_markup(self):
        out = RV.read_reviews(page(markup=False), "https://shop.example/kettle", "served")
        self.assertEqual(out["source"], "model")
        texts = [r["text"] for r in out["reviews"]]
        self.assertEqual(len(texts), 3)
        for (a, r, d, t), got in zip(REVIEWS, out["reviews"]):
            self.assertIn(t[:40], got["text"])
            self.assertEqual(got["author"], a)
            self.assertTrue(str(got["date"]).startswith(d))

    def test_markup_not_shown_falls_back_to_the_model(self):
        html_text = page().replace("<section class=\"reviews\">", "<section class=\"reviews\" hidden>")
        out = RV.read_reviews(html_text, "https://shop.example/kettle", "served")
        self.assertIn(out["source"], ("markup", "model"))   # hidden attribute: still in the text stream for this reader


class TestReaders(unittest.TestCase):
    """The value readers added on 16 Dec 19:50-20:10 (values only; the model's inputs are unchanged)."""

    def test_dates_in_more_languages(self):
        for s, iso in (("18. janv. 2026", "2026-01-18"), ("2026年1月18日", "2026-01-18"), ("2026년 1월 18일", "2026-01-18"),
                       ("2026. január 18.", "2026-01-18"), ("2026 m. sausio 18 d.", "2026-01-18"), ("12 грудня 2025", "2025-12-12"),
                       ("7. října 2025", "2025-10-07"), ("October 7, 2026", "2026-10-07"), ("07.10.2026", "2026-10-07"),
                       ("Verificeret køber15 januar 2025", "2025-01-15"), ("napísané: 24. 9. 2018", "2018-09-24"),
                       ("Date: 4/23/2019 7:22 AM", "2019-04-23"), ("5/6/2024", "2024-06-05"),
                       ("1402/11/30 19:01:35 +03:30", "2024-02-19"), ("13 مرداد 1403", "2024-08-03")):   # Persian calendar
            self.assertEqual(RV.DX.find_date(s)[0], iso, s)
        self.assertIsNone(RV.DX.find_date("Rated 4 out of 5"))
        self.assertIsNone(RV.DX.find_date("Kunde, 3 juni"))   # no year: no date

    def test_score_out_of_ten_is_not_read_as_zero(self):
        out = RV.read_card('<div class="review"><span class="score">10/10</span> <p>Lovely stay, great breakfast and a quiet room.</p></div>')
        self.assertEqual(out["rating"], "10")

    def test_star_class_token_and_css_variable(self):
        card = RV.parse('<div><span class="star5 rating"></span>Excelente</div>')
        self.assertEqual(RV.rating_v2(card), "5")
        card = RV.parse('<div>' + "".join(f'<i class="star{i} on"></i>' for i in range(1, 6)) + '</div>')
        self.assertIsNone(RV._star_token(card))   # numbered stars name positions
        card = RV.parse('<div class="el-rating" style="--el-rating-val: 4.0 ; font-size: 25px"></div>')
        self.assertEqual(RV.rating_v2(card), "4.0")

    def test_more_star_forms(self):
        cases = [('<div><span class="rl-stars">★★★★☆</span> <div class="name">Lucas <span>★ Review</span></div> <p>Holds up well, good color.</p></div>', "4"),
                 ('<div><div class="product-star-rating" data-initial-rating="4"></div> <p>Super recomendo, excelente produto.</p></div>', "4"),
                 ('<div><p class="review-card__score"><span class="s" style="--reviews-stars-best:1;--reviews-stars-fill:1;"></span> 10</p> <p>Goede ervaring, zeker weer.</p></div>', "10"),
                 ('<div><div class="rating"><div style="width:80%"></div></div> <p>Great directions helped, looks good.</p></div>', "4.0")]
        for h, want in cases:
            self.assertEqual(RV.read_card(h)["rating"], want, h[:60])

    def test_font_awesome_and_inactive_stars(self):
        stars = "".join('<span class="rating-item rating-item--active"><span class="fas fa-star"></span></span>' for _ in range(4))
        stars += '<span class="rating-item rating-item--unactive"><span class="far fa-star"></span></span>'
        out = RV.read_card(f'<div class="review"><div class="review-rating">{stars}</div> <p>Good coffee, quick delivery, well packed.</p></div>')
        self.assertEqual(out["rating"], "4")

    def test_label_is_not_the_author(self):
        card = RV.parse('<div><span>Von</span><span class="author">Jana M.</span></div>')
        e = card.xpath(".//span")[0]
        self.assertTrue(RV._not_author(e, "Von"))
        self.assertTrue(RV._not_author(e, "Note&nbsp"))
        self.assertFalse(RV._not_author(card.xpath(".//span")[1], "Jana M."))
        box = RV.parse('<div class="r-reviewratings-reviews--author">Ana</div>')
        self.assertFalse(RV._not_author(box, "Ana"))   # an author class inside a ratings widget stays
        av = RV.parse('<div><div class="reviews-img-av">JM</div><span class="name">Jana M.</span></div>')
        self.assertTrue(RV._not_author(av.xpath(".//div[@class='reviews-img-av']")[0], "JM"))   # avatar initials
        self.assertTrue(RV._not_author(e, "jana.m@example.com"))   # an e-mail address
        named = RV.parse('<div><span class="av-name">Lucas V.</span><span class="productRatingName">von <span>Arendt</span> am 28.08.2025</span></div>')
        self.assertFalse(RV._not_author(named.xpath(".//span[@class='av-name']")[0], "Lucas V."))   # "av-name" is a name
        self.assertFalse(RV._not_author(named.xpath(".//span[@class='productRatingName']/span")[0], "Arendt"))

    def test_author_cleaning(self):
        for t, want in (("Tamara A. · · Compra verificada", "Tamara A."), ("5/5 · Haroon R. · 2026-03-21 · Verified buyer", "Haroon R."),
                        ("Posted by Jane on 12 May 2024", "Jane"), ("Jean-Marc D", "Jean-Marc D")):
            self.assertEqual(RV.clean_author(t, RV.DX), want)
        card = RV.parse('<div class="review"><span>9/28/2026</span><div class="shop-reply"><b>Shop Team</b></div></div>')
        self.assertTrue(RV._not_author(card.xpath(".//span")[0], "9/28/2026"))   # a date
        self.assertTrue(RV._not_author(card.xpath(".//b")[0], "Shop Team"))      # the shop's nested answer
        self.assertTrue(RV._not_author(card.xpath(".//span")[0], "verifiedVerified purchase"))   # an icon word glued to a badge
        jd = ('<div class="jdgm-rev"><span class="jdgm-rev__author-wrapper"><span class="jdgm-rev__author">Ramon</span> '
              '<span class="jdgm-rev__location">(Switzerland)</span></span> <p class="jdgm-rev__body">More beautiful than expected, '
              'arrived quickly and well packed.</p></div>')
        got = RV.read_card_served(jd, RV._models()[1])["author"]
        self.assertIn(got, ("Ramon",))                                             # not "Ramon (Switzerland)"

    def test_split_review_list_is_joined(self):
        lis = "".join(f'<li class="review {c} depth-1"><p>Review number {i}: works well, would buy again.</p></li>'
                      for i, c in enumerate(["even", "odd alt", "byuser bypostauthor even", "odd alt"]))
        root = RV.parse(f'<ol class="commentlist">{lis}<li class="spinner-li">…</li></ol>')
        allli = root.xpath(".//li")
        picked = [allli[0], allli[1], allli[3]]          # the block finder's group missed the "byuser" card
        got = RV.with_siblings(picked)
        self.assertEqual([x.xpath("string(.)")[:16] for x in got], [x.xpath("string(.)")[:16] for x in allli[:4]])

    def test_posted_by_line_and_reply_are_not_the_text(self):
        card = RV.parse('<div class="review"><div class="meta">Posted by Unknown on 2025 Sep 9th</div><p>Great product, good pricing</p>'
                        '<div class="reply"><p>Thank you so much for your kind words, we are glad you liked it!</p></div></div>')
        self.assertTrue(RV._not_text(card.xpath(".//div[@class='meta']")[0], card))
        self.assertTrue(RV._not_text(card.xpath(".//div[@class='reply']/p")[0], card))
        self.assertFalse(RV._not_text(card.xpath(".//div[@class='review']/p")[0], card))


if __name__ == "__main__":
    unittest.main(verbosity=2)

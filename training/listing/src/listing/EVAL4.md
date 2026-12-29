# eval4: how a fresh sealed set for list pages is built

A sealed set is built once per quarter, scored once per candidate, and never handed out. The process:

1. **Select.** `listing/eval4_plan.py select` picks candidate sites from a public top-sites list, one page per brand,
   only brands `listing/brand_split.py` allows for the sealed set (no brand of the training or dev pages).
2. **Fetch.** `listing/eval4_fetch.py` fetches each page through Scrape.do (country, render wait, the brand rule).
3. **Gold.** Writers who never saw a model's answer mark every list on the page with `listing/eval4_tool.py` (tiles,
   body, outline, find, xpath, html, links, apply, accept); `listing/eval4_plan.py batches` splits the pages.
4. **Blind check.** A second writer marks a sample of the pages again; disagreements are settled before sealing.
5. **Seal.** The answer keys are sealed (a seal file with their sha256) before any candidate is scored.
6. **Score once.** Each candidate's predictions are scored once against the sealed keys (`listing/score.py`); the
   pre-registration of what counts as a win is written before the scoring.

The answer keys, the pages and the screenshots of a sealed set stay with whoever built it.

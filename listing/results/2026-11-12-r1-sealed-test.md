# Laya listing r1: sealed test result (eval3, 120 pages), 12 Nov 2026

Scored once, after the pre-registration (`LISTING_EVAL=eval3 python listing/score.py final-<variant>`).

| Variant | Pages fully right (entries and types) | First and last entry right | Entries P / R / F1 | Type accuracy | Ads P / R |
|---|---|---|---|---|---|
| Rules alone (`ship-p2d2r`) | 72 of 120 (60.0%) | 75.0% | 0.952 / 0.954 / 0.953 | 95.8% | 0.48 / 0.22 |
| **Rules + Laya (`laya-listing`, the candidate)** | 73 of 120 (60.8%) | 75.0% | 0.950 / 0.970 / 0.960 | 96.9% | 0.76 / 0.31 |
| Control: measurements-only net, no text (`features-net`) | 74 of 120 (61.7%) | 75.0% | 0.948 / 0.954 / 0.951 | 96.5% | 0.94 / 0.24 |
| Scorecard only | 72 of 120 | 75.0% | 0.951 / 0.951 / 0.951 | 95.8% | 0.48 / 0.22 |
| Laya of 11 Nov (block choice only) | 72 of 120 | 75.0% | 0.951 / 0.951 / 0.951 | 95.8% | 0.48 / 0.22 |

- Rules + Laya against rules alone, pages fully right: +0.008, 95% interval -0.033 to +0.050 (paired bootstrap, 10,000
  resamples). Pages won 4 (sites A to D), lost 3 (sites E to G).
  First and last entry: won 3, lost 3.
- On the 26 pages that have ads: fully right 6 (rules), 8 (rules + Laya), 7 (control).
- **The dev gains did not carry over.** On dev (93 pages, settings chosen there) the candidate had 54 against 50 pages
  and 75% against 67% on first and last entry. On the sealed pages only the ad numbers and entry recall moved.

## Confidence gate (`laya-listing-gated`)

| Level | Pages | Fully right | First and last right | Entries exact |
|---|---|---|---|---|
| sure (7 of 7 checks) | 41 | 35 (85%) | 98% | 93% |
| likely (6 of 7) | 28 | 23 (82%) | 86% | 82% |
| flagged (under 6) | 51 | 15 (29%) | 51% | 35% |
| sure or likely | 69 (57% of pages) | 58 (84%) | 93% | |

- Dev had said 93% fully right for "sure or likely"; the sealed figure is 84%. The pre-registration warned that the dev
  figures flatter the gate.
- The six "sure" pages that are wrong: four have every entry right and an ad label wrong or are one entry off
  (sites H to L), one misses the last three entries (site M).
- The rules alone are also fully right on 58 of those 69 pages: the gate tells good pages from bad ones, it does not
  make them better.

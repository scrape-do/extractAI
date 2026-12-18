# Spec: Laya failure capture (hard-site training data)

Status: built in the demo (`autoparser/core/failures.py`, 25 Oct 2026); language- and framework-neutral below.
Purpose: every site where the model is wrong becomes training data, so each training
round fixes the sites that broke the last one.

## 1. Trigger
| Step | Rule |
|---|---|
| When | A per-site parser is **accepted** (all build checks passed: agreement, required fields, no source conflicts, screenshot verdicts, backend referee where available). Applies to first builds and repairs. |
| Grade | For every page the build validated (pages set aside as "not a product page" excluded) and every parser field except `description`, `image`, `breadcrumbs`: the parser's value is the verified answer. Laya's value (any confidence) is right when it matches under the field's comparison rule; Laya empty where the parser has a value is a miss. `acc = right / judged`. |
| Failure site | `acc < FAILURE_LAYA_ACC` (0.85) **or** the build's strong references (screenshot verdicts, backend endpoint) proved Laya wrong on a field of this site (2+ times and 30%+ of judged values). |
| Page types | Only those in `FAILURE_PAGE_TYPES` (default `ecommerce_product`). Real-estate pages carry agents' names and phones (personal data): add after a PII review. |
| Stored grade | Every accepted parser stores `laya_grade = {acc, judged, fields{f: [right, n]}, proven_wrong[]}`, failure or not (shown on the site card). |

## 2. What is kept
| Source | When | Label |
|---|---|---|
| `build` | At once: every page the build validated | Parser output (verified) + Laya's output and confidences |
| `check` / `traffic` | Every later page the site serves while it is a failure site (`check` = Laya also ran on it) | Parser output; Laya's output on check requests |
| `harvest` | Background job: up to `FAILURE_HARVEST_PAGES` (100) more pages from the site's sitemaps | Parser output; kept only when the parser reads the page type's first two required fields (title, price) |

- Cap: `FAILURE_MAX_PAGES` (300) per site; dedupe by URL.
- Each page record: `url, request_id, ts, html (stored compressed), labels, laya, laya_conf, provenance {label: "parser-verified", parser_version, source, tenant}`.
- Site record: `key, page_type, first_ts, updated_ts, parser_version, grade, verified {validated_on, screenshots_ok/judged, endpoint_agree/judged}, pages, by_source, harvest {found, fetched, kept}`.
- Storage is the training store, not customer storage: kept even when the customer's HTML storage is off, survives resets, has its own retention policy (to be set; suggested 12 months, deletion on request per site).

## 3. Harvest rules (security)
- Sitemaps from `robots.txt` (`Sitemap:` lines) or `/sitemap.xml`, `/sitemap_index.xml`; follow sub-sitemaps (product/item/listing first), at most 12 files.
- **Only URLs on the site's own domain** (or its subdomains) are fetched, sitemaps included: robots.txt is written by the site, so a listed internal or foreign address must never be requested (SSRF).
- Page URLs must match the shape of the site's known pages: same first path segment, depth within 1.
- Fetch through the normal fetch path (egress proxy, credit accounting). 1 credit per page in live mode.
- A harvest never blocks or fails serving; errors are logged as events.

## 4. Export to training
`export_failures` writes one training task per kept page in the training pipeline's task format:
`{url, site_type, truth, label_sources, hidden, failure_site, laya_acc_on_site}`
- `truth`: non-empty scalar parser values, then the standard label rules (plausible values, visible on the page with its markup removed).
- `hidden`: the page with JSON-LD/meta/itemprop removed (same as every training page).
- `label_sources[f] = "parser-verified:v{version}:{source}"`.
- **Never export a site that appears in any sealed or evaluation set** (`--exclude-tasks`), so the loop cannot leak into a test.
- Cap per site per round (`--max-per-site`, default 200) so no single site dominates.

## 5. Before training on these labels (blocking)
| Check | Why |
|---|---|
| The writer model's licence | The labels come from AI-written parsers. If you train on labels from AI-written parsers, use a model whose licence allows training on its outputs. |
| Personal data | Keep product pages only until a PII review; never train on agent contacts. |
| Poisoning | A site owner writes both the page and, through it, the label. Cap pages per site, per customer and per parser version; hold sealed sets outside the loop; compare each new model on sealed sets before release; fetch a sample from a second IP pool to detect cloaking. |

## 6. UI and API
- Site card: "Laya NN% here" for every graded site; failure sites: "Laya NN% here · N pages kept" (warning colour).
- Filter chip "Laya failures".
- Feed events: `laya.failure {key, acc, fields, proven_wrong, pages}`, `failure.harvested {key, found, fetched, kept}`.
- Key view: `laya_grade {acc, judged, proven_wrong}`, `laya_failure {acc, pages, by_source, harvest}`.

## 7. Settings
| Name | Default | Meaning |
|---|---|---|
| `FAILURE_CAPTURE` | true | Grade every accepted parser; keep failure sites |
| `FAILURE_LAYA_ACC` | 0.85 | Below this site accuracy, a failure site |
| `FAILURE_MAX_PAGES` | 300 | Pages kept per site |
| `FAILURE_HARVEST_PAGES` | 100 | Extra sitemap pages per failure site (0 = off) |
| `FAILURE_PAGE_TYPES` | ecommerce_product | Page types kept |

## 8. Acceptance tests (implemented in `autoparser/tests/test_failures.py`)
1. Grade counts right / wrong / missed per field and skips set-aside pages and long fields.
2. A site above the threshold is a failure only when a field was proven wrong by screenshots or the backend.
3. Pages dedupe by URL, stop at the cap, need a label, and carry provenance.
4. A site that is not marked keeps nothing.
5. Harvest never fetches a foreign or internal address listed in robots.txt or a sitemap, keeps only product-shaped pages the parser can read, and respects the harvest count.
6. Export removes markup, applies label rules, tags label sources, and excludes every host found in the exclusion files.

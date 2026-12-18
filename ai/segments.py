"""Page segments for training diversity and per-segment success rates (24 Oct 2026).
  segment(raw_html, url) -> {"platform", "framework", "selectors", "lang", "size"}
platform   shop software (shopify, woocommerce, magento, prestashop, ...) or "custom"
framework  front-end stack (nextjs, nuxt, astro, gatsby, angular, vue, react, sveltekit) or "server-html"
selectors  meaningful | hashed (CSS-in-JS, CSS modules, random) | utility (Tailwind-style) | legacy (tables/font, few classes)
lang       <html lang> primary subtag, else the TLD
size       html size bucket: s (<100 KB), m (<500 KB), l
Works on full HTML and, with fewer signals (no scripts), on the corpus's slim HTML.
"""
import re
from collections import Counter
from urllib.parse import urlparse

PLATFORMS = [  # first match wins; patterns seen in markup, asset URLs or generator tags
    ("shopify", r"cdn\.shopify\.com|shopify\.com/s/files|Shopify\.theme|myshopify\.com"),
    ("woocommerce", r"woocommerce|wc-block|wp-content/plugins/woocommerce"),
    ("magento", r"Magento_|data-mage-init|/static/version\d+/frontend/|(?<![a-z])mage/(?:cookies|requirejs)|text/x-magento-init"),
    ("prestashop", r"prestashop|/modules/ps_|id_product="),
    ("shopware", r"shopware|/bundles/storefront/"),
    ("bigcommerce", r"bigcommerce|cdn\d*\.bigcommerce\.com|stencil-"),
    ("opencart", r"route=product/product|catalog/view/theme"),
    ("wix", r"wixstatic\.com|_wixCssImports|wix-image"),
    ("squarespace", r"squarespace(?:-cdn)?\.com|static1\.squarespace"),
    ("webflow", r"webflow\.(?:com|io)|w-commerce"),
    ("ecwid", r"ecwid"),
    ("shoper", r"shoper\.pl|/libraries/shoper"),
    ("ideasoft_ticimax", r"ideasoft|ticimax|ikas\.com|myikas"),
    ("1c_bitrix", r"bitrix/|/upload/iblock/"),
    ("tilda", r"tildacdn|tilda\.ws"),
    ("salesforce_cc", r"demandware|/on/demandware\.static/"),
    ("sap_hybris", r"/_ui/responsive/|hybris"),
    ("wordpress", r"wp-content|wp-includes"),
]
FRAMEWORKS = [
    ("nextjs", r"/_next/(?:static|image)|__NEXT_DATA__|next-route-announcer"),
    ("nuxt", r"/_nuxt/|__NUXT__|data-n-head"),
    ("astro", r"astro-island|data-astro-cid|/_astro/"),
    ("gatsby", r"___gatsby|gatsby-image"),
    ("sveltekit", r"__sveltekit|data-sveltekit|svelte-[a-z0-9]{5,}"),
    ("angular", r"ng-version|_ngcontent-|ng-star-inserted"),
    ("vue", r"data-v-[0-9a-f]{6,8}"),
    ("react", r"data-reactroot|__react|react-dom"),
]
_CLASS = re.compile(r'class="([^"]{1,600})"')
_HASHED = re.compile(r"^(?:css-[a-z0-9]{4,}|sc-[a-zA-Z0-9]{4,}|jsx-\d+|_[a-zA-Z0-9]{5,}|[a-zA-Z]+_[a-zA-Z]+__[a-zA-Z0-9_-]{4,}|"
                     r"[a-z]{1,3}-[A-Za-z0-9]{5,8}|[a-zA-Z]*[0-9][a-zA-Z0-9]*[A-Z][a-zA-Z0-9]*)$")
_UTILITY = re.compile(r"^(?:-?(?:m|p)[trblxy]?-\d|flex|grid|gap-|text-(?:xs|sm|lg|xl|\d)|font-(?:bold|medium|semibold)|w-\d|h-\d|"
                      r"items-|justify-|rounded|bg-|border-|col-(?:xs|sm|md|lg)-\d|d-(?:flex|none|block))")
_LEGACY = re.compile(r"<(?:font|center|table|td)\b", re.I)


def _first(rules, s):
    for name, pat in rules:
        if re.search(pat, s, re.I if name not in ("vue",) else 0):
            return name
    return None


def selector_style(raw):
    toks = [t for m in _CLASS.finditer(raw[:400000]) for t in m.group(1).split()]
    n_tags = raw.count("<") or 1
    if len(toks) < 40 or len(toks) / n_tags < 0.15:
        return "legacy" if len(_LEGACY.findall(raw[:400000])) > 20 else "few-classes"
    c = Counter("hashed" if _HASHED.match(t) else "utility" if _UTILITY.match(t) else "meaningful" for t in toks)
    share = {k: v / len(toks) for k, v in c.items()}
    if share.get("hashed", 0) >= 0.25:
        return "hashed"
    if share.get("utility", 0) >= 0.30:
        return "utility"
    return "meaningful"


def segment(raw, url):
    host = (urlparse(url).hostname or "").removeprefix("www.")
    m = re.search(r"<html[^>]*\blang=[\"']?([a-zA-Z]{2,3})", raw[:5000])
    lang = m.group(1).lower() if m else ("tld:" + host.rsplit(".", 1)[-1])
    size = "s" if len(raw) < 100_000 else "m" if len(raw) < 500_000 else "l"
    return {"platform": _first(PLATFORMS, raw) or "custom", "framework": _first(FRAMEWORKS, raw) or "server-html",
            "selectors": selector_style(raw), "lang": lang, "size": size}

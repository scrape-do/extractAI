"""Look at a site's sitemap structure (child sitemap names, a few URLs) to set its detail-page pattern for b_sample.py.
python b_sitemap_peek.py <sitemap_url> [<sitemap_url> ...]  (direct fetch, Scrape.do when blocked)"""
import sys

import b_sample


def main():
    for sm in sys.argv[1:]:
        try:
            xml, how = b_sample.get(sm)
        except Exception as e:
            print("==", sm, "ERR", type(e).__name__)
            continue
        ls = b_sample.locs(xml)
        kind = "index" if "<sitemapindex" in xml[:3000] else "urlset"
        print(f"== {sm} [{how}] {kind} {len(ls)} locs")
        for x in ls[:8]:
            print("    ", x[:150])
        if len(ls) > 8:
            print("     ...", ls[-1][:150])


if __name__ == "__main__":
    main()

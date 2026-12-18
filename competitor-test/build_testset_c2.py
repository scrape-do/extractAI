"""Part C2: the 116 first-run URLs, with a 10-URL dev slice (6 product, 4 real estate) drawn at random for tuning.
The dev slice is dropped from every C2 score. Writes data/c2/testset.json (dev: true/false) and data/c2/dev_uids.txt."""
import os
import random
import sys

import ctlib


def main():
    t = ctlib.load_json(os.path.join(ctlib.ROOT_DATA, "testset.json"))
    rnd = random.Random("c2-dev-20261028")
    prod = [x["uid"] for x in t if x["page_type"] == "ecommerce_product"]
    re_ = [x["uid"] for x in t if x["page_type"] == "real_estate_listing"]
    dev = set(rnd.sample(prod, 6) + rnd.sample(re_, 4))
    for x in t:
        x["dev"] = x["uid"] in dev
    ctlib.save_json(os.path.join(ctlib.ROOT_DATA, "c2", "testset.json"), t)
    ctlib.write_text(os.path.join(ctlib.ROOT_DATA, "c2", "dev_uids.txt"), "\n".join(sorted(dev)) + "\n")
    print("dev slice:", sorted(dev))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# Sources of `training/listing/src/`

Verbatim copies of repo files, made by `python training/listing/copy_src.py` (the import closure of the
retraining entry points; `--check` compares the copy with the repo). The layout mirrors the repo, so the copied
`listing/common.py` finds `ai/` and `autoparser/` next to itself. Code, briefs and docs only: no data, no gold,
no test pages, no `.env`.

67 files.

| Copy (`src/...`) | Origin (repo root) | Bytes | sha256 (12) |
|---|---|---|---|
| `listing/ads.py` | `listing/ads.py` | 14,819 | `d5b4052d0e82` |
| `listing/approach_b.py` | `listing/approach_b.py` | 16,479 | `2ee439ce3f90` |
| `listing/approach_c.py` | `listing/approach_c.py` | 9,280 | `ccce20a4ef85` |
| `listing/approach_d.py` | `listing/approach_d.py` | 4,515 | `7cffd97c0762` |
| `listing/approach_e.py` | `listing/approach_e.py` | 1,543 | `9a83c7a178bd` |
| `listing/assemble.py` | `listing/assemble.py` | 4,806 | `38c2e08e70db` |
| `listing/assemble2.py` | `listing/assemble2.py` | 11,111 | `148f71d89702` |
| `listing/brand_split.py` | `listing/brand_split.py` | 3,949 | `82a063e0f3b0` |
| `listing/c_train.py` | `listing/c_train.py` | 8,008 | `3f2ca595c475` |
| `listing/common.py` | `listing/common.py` | 9,957 | `8ff0a39997f1` |
| `listing/dom.py` | `listing/dom.py` | 8,510 | `a49a6f3401d1` |
| `listing/embedded.py` | `listing/embedded.py` | 17,666 | `8d16d6b31364` |
| `listing/entries_v2.py` | `listing/entries_v2.py` | 10,967 | `9ec9c3ce6fa9` |
| `listing/eval3_plan.py` | `listing/eval3_plan.py` | 3,376 | `a39df0c532ce` |
| `listing/eval4_fetch.py` | `listing/eval4_fetch.py` | 6,525 | `f2136b0952a3` |
| `listing/eval4_plan.py` | `listing/eval4_plan.py` | 6,596 | `5d2f38279b83` |
| `listing/eval4_tool.py` | `listing/eval4_tool.py` | 11,158 | `9ae20b9f45e7` |
| `listing/expand_specs.py` | `listing/expand_specs.py` | 57,124 | `317c55a3fb9c` |
| `listing/factory.py` | `listing/factory.py` | 60,333 | `58dffa587e7b` |
| `listing/factory_api.py` | `listing/factory_api.py` | 40,655 | `753bb5ba4fda` |
| `listing/factory_calib.py` | `listing/factory_calib.py` | 5,191 | `468826493a57` |
| `listing/fam.py` | `listing/fam.py` | 66,880 | `d0d98c7592ff` |
| `listing/fetch.py` | `listing/fetch.py` | 6,183 | `efa962074f2b` |
| `listing/gold_all.py` | `listing/gold_all.py` | 1,885 | `17bf343d7fa6` |
| `listing/gold_tool.py` | `listing/gold_tool.py` | 7,460 | `a4dcfc01f367` |
| `listing/groups.py` | `listing/groups.py` | 11,094 | `ebe82a3fe8e3` |
| `listing/guard.py` | `listing/guard.py` | 9,092 | `63f0b0cd5fdc` |
| `listing/labels2.py` | `listing/labels2.py` | 5,344 | `81ef674ed452` |
| `listing/lfields.py` | `listing/lfields.py` | 15,410 | `17f3a358c20e` |
| `listing/ll_data.py` | `listing/ll_data.py` | 10,423 | `69f684e7e162` |
| `listing/ll_feat.py` | `listing/ll_feat.py` | 39,325 | `70ced694d277` |
| `listing/ll_final.py` | `listing/ll_final.py` | 26,577 | `1294b81bd3e7` |
| `listing/ll_gate.py` | `listing/ll_gate.py` | 21,345 | `acf60a9a6c1b` |
| `listing/ll_model.py` | `listing/ll_model.py` | 11,134 | `c037c16bfaf9` |
| `listing/ll_pod.py` | `listing/ll_pod.py` | 3,316 | `278f09f8e42e` |
| `listing/ll_report.py` | `listing/ll_report.py` | 3,838 | `9ecce184edb4` |
| `listing/ll_run.py` | `listing/ll_run.py` | 54,081 | `7b76e359258f` |
| `listing/ll_sel.py` | `listing/ll_sel.py` | 10,473 | `22eb4d69fa7c` |
| `listing/norm.py` | `listing/norm.py` | 6,139 | `5ae0f186cbeb` |
| `listing/p2.py` | `listing/p2.py` | 3,745 | `77c6375f1f10` |
| `listing/rank.py` | `listing/rank.py` | 4,675 | `df84dd2dfb57` |
| `listing/render.py` | `listing/render.py` | 5,689 | `b5f164ea1d3a` |
| `listing/run.py` | `listing/run.py` | 6,513 | `bd2536c4afb1` |
| `listing/score.py` | `listing/score.py` | 9,367 | `48185c3da33c` |
| `listing/spec.py` | `listing/spec.py` | 6,086 | `401ac14b89e8` |
| `listing/train_labels.py` | `listing/train_labels.py` | 10,649 | `a0dd431bef4a` |
| `listing/typemodel.py` | `listing/typemodel.py` | 4,228 | `e3a3df7f434c` |
| `listing/validity.py` | `listing/validity.py` | 7,659 | `f84584815d7c` |
| `listing/values_v2.py` | `listing/values_v2.py` | 16,102 | `5a879352eba2` |
| `listing/values_v3.py` | `listing/values_v3.py` | 19,820 | `da2baea926d1` |
| `listing/values_v4.py` | `listing/values_v4.py` | 4,573 | `9cb80543fd70` |
| `listing/values_v5.py` | `listing/values_v5.py` | 12,232 | `6b4d2621e3b6` |
| `ai/candidates.py` | `ai/candidates.py` | 69,483 | `7943a8c20451` |
| `ai/dates.py` | `ai/dates.py` | 4,326 | `6e41b7f905c0` |
| `ai/product_finders.py` | `ai/product_finders.py` | 7,511 | `c8e49d0b5564` |
| `ai/re_area3.py` | `ai/re_area3.py` | 9,595 | `ac424a91579b` |
| `ai/re_finders.py` | `ai/re_finders.py` | 43,061 | `00fc41f37838` |
| `autoparser/core/__init__.py` | `autoparser/core/__init__.py` | 0 | `e3b0c44298fc` |
| `autoparser/core/secrets_env.py` | `autoparser/core/secrets_env.py` | 2,257 | `d033e37248ef` |
| `listing/README.md` | `listing/README.md` | 12,627 | `af3efb936a68` |
| `listing/FACTORY.md` | `listing/FACTORY.md` | 6,465 | `8ef660f2cf00` |
| `listing/EVAL4.md` | `listing/EVAL4.md` | 1,225 | `b633d1095a93` |
| `listing/factory_briefs/JUDGE.md` | `listing/factory_briefs/JUDGE.md` | 2,662 | `64a018fe93b4` |
| `listing/factory_briefs/SCOUT.md` | `listing/factory_briefs/SCOUT.md` | 4,473 | `3b7c33794e58` |
| `listing/factory_briefs/WORKER.md` | `listing/factory_briefs/WORKER.md` | 1,043 | `6b98c65649a3` |
| `listing/factory_briefs/WRITER.md` | `listing/factory_briefs/WRITER.md` | 8,879 | `e39841d3bdd5` |
| `listing/tests/test_factory_api.py` | `listing/tests/test_factory_api.py` | 22,664 | `ac130f8536dc` |

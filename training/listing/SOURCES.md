# Sources of `training/listing/src/`

Verbatim copies of repo files, made by `python training/listing/copy_src.py` (the import closure of the
retraining entry points; `--check` compares the copy with the repo). The layout mirrors the repo, so the copied
`listing/common.py` finds `ai/` and `autoparser/` next to itself. Code, briefs and docs only: no data, no gold,
no test pages, no `.env`.

67 files.

| Copy (`src/...`) | Origin (repo root) | Bytes | sha256 (12) |
|---|---|---|---|
| `listing/ads.py` | `listing/ads.py` | 15,235 | `630fd1b5cf25` |
| `listing/approach_b.py` | `listing/approach_b.py` | 16,850 | `7da8f30e2342` |
| `listing/approach_c.py` | `listing/approach_c.py` | 9,280 | `ccce20a4ef85` |
| `listing/approach_d.py` | `listing/approach_d.py` | 4,446 | `e1577460a1e4` |
| `listing/approach_e.py` | `listing/approach_e.py` | 1,543 | `9a83c7a178bd` |
| `listing/assemble.py` | `listing/assemble.py` | 4,806 | `38c2e08e70db` |
| `listing/assemble2.py` | `listing/assemble2.py` | 11,353 | `696bd18a1827` |
| `listing/brand_split.py` | `listing/brand_split.py` | 3,973 | `f8a957d9f90a` |
| `listing/c_train.py` | `listing/c_train.py` | 8,173 | `f913b3a62e99` |
| `listing/common.py` | `listing/common.py` | 10,445 | `612afcd0f1a3` |
| `listing/dom.py` | `listing/dom.py` | 8,510 | `a49a6f3401d1` |
| `listing/embedded.py` | `listing/embedded.py` | 17,404 | `9bd851c50125` |
| `listing/entries_v2.py` | `listing/entries_v2.py` | 11,349 | `4d1ac5ad1ec4` |
| `listing/eval3_plan.py` | `listing/eval3_plan.py` | 3,395 | `1655aa0b5b01` |
| `listing/eval4_fetch.py` | `listing/eval4_fetch.py` | 6,541 | `1dc50feee8b3` |
| `listing/eval4_plan.py` | `listing/eval4_plan.py` | 6,612 | `841ecd6a48ca` |
| `listing/eval4_tool.py` | `listing/eval4_tool.py` | 11,216 | `1034605d3e46` |
| `listing/expand_specs.py` | `listing/expand_specs.py` | 57,176 | `5027aae8c0a0` |
| `listing/factory.py` | `listing/factory.py` | 61,660 | `d08324055e7d` |
| `listing/factory_api.py` | `listing/factory_api.py` | 40,669 | `53bdd698c202` |
| `listing/factory_calib.py` | `listing/factory_calib.py` | 5,191 | `468826493a57` |
| `listing/fam.py` | `listing/fam.py` | 68,318 | `2f57da85fe1e` |
| `listing/fetch.py` | `listing/fetch.py` | 6,314 | `4df4186209c0` |
| `listing/gold_all.py` | `listing/gold_all.py` | 1,885 | `17bf343d7fa6` |
| `listing/gold_tool.py` | `listing/gold_tool.py` | 7,639 | `f2f3578eee03` |
| `listing/groups.py` | `listing/groups.py` | 11,094 | `ebe82a3fe8e3` |
| `listing/guard.py` | `listing/guard.py` | 9,326 | `1f46d8c8cde0` |
| `listing/labels2.py` | `listing/labels2.py` | 5,491 | `70adf1c1c7f5` |
| `listing/lfields.py` | `listing/lfields.py` | 15,528 | `475f86613772` |
| `listing/ll_data.py` | `listing/ll_data.py` | 10,471 | `c783f4b0b91b` |
| `listing/ll_feat.py` | `listing/ll_feat.py` | 40,235 | `f42ece348910` |
| `listing/ll_final.py` | `listing/ll_final.py` | 27,102 | `bd64dbc61732` |
| `listing/ll_gate.py` | `listing/ll_gate.py` | 21,368 | `833180a6f6ad` |
| `listing/ll_model.py` | `listing/ll_model.py` | 11,345 | `f8807284b25a` |
| `listing/ll_pod.py` | `listing/ll_pod.py` | 3,316 | `278f09f8e42e` |
| `listing/ll_report.py` | `listing/ll_report.py` | 3,909 | `0bb3bc6c22d6` |
| `listing/ll_run.py` | `listing/ll_run.py` | 55,301 | `7f50cfb8ce5e` |
| `listing/ll_sel.py` | `listing/ll_sel.py` | 10,493 | `5b1fd24f374f` |
| `listing/norm.py` | `listing/norm.py` | 6,139 | `5ae0f186cbeb` |
| `listing/p2.py` | `listing/p2.py` | 3,861 | `c0ecbd5f19c9` |
| `listing/rank.py` | `listing/rank.py` | 4,807 | `2346010ab3bb` |
| `listing/render.py` | `listing/render.py` | 5,702 | `116214f84673` |
| `listing/run.py` | `listing/run.py` | 6,655 | `f465154c0da0` |
| `listing/score.py` | `listing/score.py` | 9,575 | `34a1e5b7d014` |
| `listing/spec.py` | `listing/spec.py` | 6,086 | `401ac14b89e8` |
| `listing/train_labels.py` | `listing/train_labels.py` | 10,649 | `a0dd431bef4a` |
| `listing/typemodel.py` | `listing/typemodel.py` | 4,228 | `e3a3df7f434c` |
| `listing/validity.py` | `listing/validity.py` | 7,845 | `358247531ba1` |
| `listing/values_v2.py` | `listing/values_v2.py` | 16,578 | `d6a443468091` |
| `listing/values_v3.py` | `listing/values_v3.py` | 20,488 | `3e101f4021b5` |
| `listing/values_v4.py` | `listing/values_v4.py` | 4,733 | `a2da013b2f1c` |
| `listing/values_v5.py` | `listing/values_v5.py` | 12,517 | `cce752266833` |
| `ai/candidates.py` | `ai/candidates.py` | 70,083 | `76c51a370ccb` |
| `ai/dates.py` | `ai/dates.py` | 4,326 | `6e41b7f905c0` |
| `ai/product_finders.py` | `ai/product_finders.py` | 7,525 | `8d60616e1420` |
| `ai/re_area3.py` | `ai/re_area3.py` | 9,912 | `8f7f8fd68491` |
| `ai/re_finders.py` | `ai/re_finders.py` | 44,000 | `4d723f21beb7` |
| `autoparser/core/__init__.py` | `autoparser/core/__init__.py` | 0 | `e3b0c44298fc` |
| `autoparser/core/secrets_env.py` | `autoparser/core/secrets_env.py` | 2,257 | `d033e37248ef` |
| `listing/README.md` | `listing/README.md` | 13,184 | `e1a0353e8a9a` |
| `listing/FACTORY.md` | `listing/FACTORY.md` | 6,502 | `7a83637e3595` |
| `listing/EVAL4.md` | `listing/EVAL4.md` | 1,225 | `b633d1095a93` |
| `listing/factory_briefs/JUDGE.md` | `listing/factory_briefs/JUDGE.md` | 2,712 | `956568d9213f` |
| `listing/factory_briefs/SCOUT.md` | `listing/factory_briefs/SCOUT.md` | 4,594 | `c694bd8ba628` |
| `listing/factory_briefs/WORKER.md` | `listing/factory_briefs/WORKER.md` | 1,058 | `a328cba1aad9` |
| `listing/factory_briefs/WRITER.md` | `listing/factory_briefs/WRITER.md` | 9,141 | `8d63ccf74795` |
| `listing/tests/test_factory_api.py` | `listing/tests/test_factory_api.py` | 22,664 | `ac130f8536dc` |

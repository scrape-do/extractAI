## Laya rounds (RTX 4090, one page at a time; headline key unless marked strict)

| round | dev: fields at 95% (threshold) | WDC: precision / returned | real traffic: precision / returned | WDC fields (strict) | real-traffic fields (strict) | site type WDC / real | p50 / p95 ms |
|---|---|---|---|---|---|---|---|
| r2 | 52.7% (0.47) | 94.0% / 66.6% | 94.0% / 52.2% | 75.4% (72.0%) | 66.0% (60.6%) | 86.7% / 68.8% | 165 / 396 |
| r3e1 | 59.9% (0.59) | 96.2% / 70.4% | 96.5% / 59.6% | 79.5% (76.2%) | 75.1% (71.0%) | 87.9% / 76.5% | 165 / 394 |
| r4 | 56.0% (0.92) | 96.7% / 67.7% | 96.5% / 56.6% | 79.5% (76.2%) | 73.7% (69.8%) | 87.6% / 77.2% | 166 / 394 |
| r4b | 63.8% (0.60) | 96.6% / 71.2% | 95.1% / 63.9% | 78.6% (75.2%) | 73.7% (69.9%) | 87.6% / 76.8% | 165 / 394 |
| r5a | 58.4% (0.80) | 96.7% / 66.4% | 96.7% / 59.0% | 78.5% (75.2%) | 75.5% (71.7%) | 85.6% / 77.8% | 166 / 399 |
| r5b | 63.8% (0.92) | 95.9% / 71.9% | 95.5% / 64.5% | 79.0% (75.7%) | 74.5% (70.8%) | 87.8% / 77.4% | 165 / 389 |

pick (highest dev coverage at 95% precision, ties by dev field accuracy): **r5b**, 63.8% of dev fields at threshold 0.92

## LLM baselines (plain field accuracy; they carry no confidences)

| model | WDC: site type / fields (strict) | real traffic: site type / fields (strict) | p50 ms (1 at a time) |
|---|---|---|---|
| LiquidAI_LFM2-1.2B-Extract | 24.3% / 44.8% (38.5%) | - | 491 |
| Qwen_Qwen3.5-2B | 47.6% / 46.0% (41.4%) | - | 995 |
| Qwen_Qwen3.5-4B | 64.7% / 60.5% (54.7%) | - | 1172 |
| Qwen_Qwen3.5-9B | 66.2% / 57.5% (53.7%) | - | 1992 |
| gemma-e2b-lora | 82.8% / 60.5% (56.9%) | - | 382 |
| gemma-e2b-lora20k | 87.2% / 59.6% (56.8%) | 77.5% / 55.4% (50.4%) | 553 |
| google_gemma-4-12B-it | 62.1% / 53.2% (49.8%) | - | 3151 |
| google_gemma-4-E2B-it | 65.3% / 55.1% (50.0%) | - | 769 |
| google_gemma-4-E4B-it | 68.3% / 57.2% (53.1%) | - | 1228 |
| inference-net_Schematron-3B | 66.1% / 59.3% (54.7%) | - | 1057 |
| mistralai_Ministral-3-3B-Instruct-2512 | 0.0% / 0.0% (0.0%) | - | 0 |
| numind_NuExtract-2.0-2B | 12.6% / 7.9% (7.4%) | - | 442 |
| numind_NuExtract3 | 68.2% / 56.9% (51.0%) | - | 1324 |

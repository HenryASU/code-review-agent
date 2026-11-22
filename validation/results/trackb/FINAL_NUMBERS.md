# Track B: final numbers

All runs use the same Claude Code reviews and model (`claude-sonnet-4-6`) as the published standard
fixer. Scores are hidden-test passes, scored the same way as the benchmark (scoring parity: 10/10).
Five results cut short by an exhausted API credit are in `excluded_credit_exhausted/` and are not counted.

## crfix versions on the 20 development cases (`subset20.json`)

| Version | Cases | crfix tests | Standard fixer | Cost per case | "must add" rejections |
|---|---:|---:|---:|---:|---:|
| v1: strict checks, 30-turn loop, no caching | 16 | 8 / 24 | 10 / 24 | $3.23 | 64 |
| v2: relaxed checks, 12-turn cap, caching | 20 | 9 / 32 | 11 / 32 | $0.87 | 5 |
| final: v2 with a 20-turn cap | 20 | 10 / 32 | 11 / 32 | $1.08 | n/a |

## Final config on all 50 cases

| Set | Cases | Tests | crfix | Standard fixer | crfix better | Standard better | Same | Sign test p |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Development (`subset20.json`) | 20 | 32 | 10 | 11 | 0 | 1 | 19 | 1.00 |
| Held-out (`heldout20.json`) | 20 | 52 | 10 | 13 | 0 | 3 | 17 | 0.25 |
| Held-out 2 (`heldout_b20.json`, first 10) | 10 | 31 | 4 | 5 | 1 | 2 | 7 | 1.00 |
| **All** | **50** | **115** | **24 (20.9%)** | **29 (25.2%)** | **1** | **6** | **43** | **0.12** |

- Review comments: 369. Fixed 293, "no change" 17, gave up at the loop cap 47 (12.7%).
- Cost: $61.00 for the 50 cases, $1.22 per case.

## Ablation: repo map on vs off (held-out, 20 cases, 52 tests)

| | Tests passed | Cost | Map tool calls (definition / references) |
|---|---:|---:|---:|
| Repo map on | 10 | $24.82 | 48 / 4 |
| Repo map off | 10 | $24.09 | none (tool not offered) |

The two differ on 2 cases, one each way (mypy-6803: on 1, off 0; skypilot-1144: on 0, off 1).
Sign test p = 1.00: no measurable effect of the repo map in this setup.

## Spend
- November 3–17 runs: v1 $51.65 plus Steps 4–6 under $1, v2 $17.37, final config $23.38 (including excluded results).
- November 19–20 runs: shared ledger total $69.83, which includes a $3 margin added after a container restart.
- Console reported a 95% prompt-cache hit rate and about $71 saved over 7 days.

## Same runs, scored on the paper's 234 validated tests

`validation/rescore_validated.py` applies `run_trackb.validated_indices` (a test counts when its comment
survived c-CRAB's validation stage) to the saved per-test results. Sanity check: the published stock run
over all 184 instances gives 75/234 = 32.1%, the paper's number for Claude Code.

| Run | Cases | Validated tests | crfix | Standard fixer | crfix better | Standard better | Sign test p |
|---|---:|---:|---:|---:|---:|---:|---:|
| v1, development (16 finished) | 16 | 17 | 7 | 7 | 0 | 0 | 1.00 |
| v2, development | 20 | 21 | 7 | 8 | 0 | 1 | 1.00 |
| final, development | 20 | 21 | 8 | 8 | 0 | 0 | 1.00 |
| final, held-out | 20 | 26 | 9 | 11 | 0 | 2 | 0.50 |
| final, held-out 2 (first 10) | 10 | 14 | 3 | 3 | 1 | 2 | 1.00 |
| **final, all** | **50** | **61** | **20 (32.8%)** | **22 (36.1%)** | **1** | **4** | **0.38** |
| final, held-out only (both sets) | 30 | 40 | 12 | 14 | 1 | 4 | 0.38 |
| ablation: repo map off, held-out | 20 | 26 | 8 | 11 | 0 | 3 | 0.25 |

On the validated tests, the repo-map ablation is map on 9/26 vs map off 8/26 on the same 20 cases.

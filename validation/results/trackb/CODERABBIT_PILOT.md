# CodeRabbit Track B report

Sample: `sample10` (10 c-CRAB instances plus sympy, 11 reviewed). Model: `claude-sonnet-4-6`, `claude-code` backend (Claude subscription, no API cost).

## 1. Review collection

CodeRabbit CLI reviewed all 11 sample10 instances, unattended, between 2026-11-22 02:00 and 05:10. The free tier rate-limited the run about 10 times, with waits from 1.5 to 30 minutes. Each wait was served and no instance was dropped.

| Instance | CodeRabbit findings |
|---|---|
| PrefectHQ__prefect-14313 | 12 |
| qutebrowser__qutebrowser-3590 | 4 |
| pandas-dev__pandas-14737 | 3 |
| python-telegram-bot-3514 | 2 |
| huggingface__diffusers-792 | 2 |
| scikit-learn-9802 | 2 |
| saleor__saleor-5611 | 1 |
| matplotlib-17892 | 1 |
| python-telegram-bot-4168 | 1 |
| sympy-18605 | 0 |
| ansible-51415 | 0 |
| **Total** | **28** |

Instances with 0 findings (sympy, ansible) have nothing to fix, so they have no result directory. That is why `results/trackb/claude-sonnet-4-6-claude-code-coderabbit/` holds 9 instances, not 11.

## 2. Fix results on CodeRabbit reviews

Both resolvers got the same findings, the same tests and the same model.

| Resolver | c-CRAB tests passed | Instances with a pass |
|---|---|---|
| crfix | 2 / 19 | python-telegram-bot-3514, scikit-learn-9802 |
| stock c-CRAB resolver | 2 / 19 | python-telegram-bot-3514, scikit-learn-9802 |

- crfix's own checks and judge accepted 26 of 28 findings. The 2 failures were on prefect (`no accepted submit_fix_plan`).
- On validated tests, crfix passes 2 / 13. The stock result files carry no validated-test field. Its 2 passes are on the same instances, so it is likely also 2 / 13, but this was not verified.
- Result: a tie. Accepting a fix (passing crfix's own checks) did not translate into passing the c-CRAB tests.

## 3. Against Claude Code reviews (same instances)

| Review source | Resolver | Tests passed (all) | Validated tests |
|---|---|---|---|
| Claude Code | crfix | 6 / 21 | 6 / 14 |
| Claude Code | stock | not recomputed here | 5 / 14 (commit 619f097) |
| CodeRabbit | crfix | 2 / 19 | 2 / 13 |
| CodeRabbit | stock | 2 / 19 | not recorded |

- CodeRabbit produced 28 findings against 63 from Claude Code on the same instances, and a third of the test passes (2 vs 6).
- The most likely cause is review quality, not the resolver: both resolvers do equally poorly on CodeRabbit input.
- crfix's edge over stock (6 vs 5 validated) appears only on Claude Code reviews. CodeRabbit gave no signal to separate the two.

## 4. Caveats

- Pilot size. n = 10 instances, so a 2-vs-2 tie says nothing about relative resolver strength.
- Numbers come from the `result.json` files. Scoring was not rerun and the `cr_pipeline` summary was not cross-checked.
- Stock python-telegram-bot-3514 had container-start failures and retries early in `cr_pipeline.log`. A final result exists.
- The CodeRabbit crfix runs took 76 minutes in total, against 661 minutes for the Claude Code run. This was not investigated.

## 5. Takeaway

This is the first reported CodeRabbit number for c-CRAB, the gap `NEXT_STEPS.md` flagged: **2 / 19 for both resolvers on sample10**. CodeRabbit's review quality limits the outcome. A full-subset run would be needed to say more.

## Sources

- crfix: `validation/results/trackb/claude-sonnet-4-6-claude-code-coderabbit/*/result.json`
- stock: `~/ccrab-work/stock_cr/*/result.json`
- Collection log: `~/ccrab-work/cr_collect.log`; fix pipeline log: `~/ccrab-work/cr_pipeline.log`
- Claude Code comparison: `validation/results/trackb/claude-sonnet-4-6-claude-code-sample10/`

## Corrections used in the final report

- **Same denominators.** sympy-18605 and ansible-51415 got no CodeRabbit findings. Under c-CRAB's rule, a fixer
  that changes nothing fails those tests, so they stay in: 11 cases, 22 tests, 15 validated. Both fixers:
  2/22 (all), 2/15 (validated). The stock validated count follows from its 2 passes being on
  python-telegram-bot-3514 and scikit-learn-9802, each with exactly one test, both validated.
- **Claude Code comparison on the same 11 cases** uses the full run, not the earlier pilot: crfix 6/22 (6/15
  validated), published stock 6/22 (6/15). The pilot's 6 vs 5 did not repeat in the full run (5/14 vs 5/14 on
  sample10), so there is no crfix edge on Claude Code reviews either.
- Claude Code wrote 70 comments on these 11 cases (63 on sample10 plus 7 on python-telegram-bot-3514); CodeRabbit wrote 28.
- Recomputed from the per-case files now in the repository (`claude-sonnet-4-6-claude-code-coderabbit/`,
  `stock-coderabbit/`, raw reviews in `stock-coderabbit/reviews/`): crfix 2/22 (2/15 validated), stock 2/22
  (2/15 validated), passes on python-telegram-bot-3514 and scikit-learn-9802 for both; 28 findings, crfix
  accepted 26; sympy-18605 and ansible-51415 reviews end with "No findings".

# Track B: crfix vs stock — `claude-sonnet-4-6-claude-code-sample10`

10 of 184 instances done. Stock = published c-CRAB run (Claude Code + claude-sonnet-4-6).

| Tests | n | crfix passed | stock passed | crfix better | stock better |
|---|---:|---:|---:|---:|---:|
| All scored (released harness) | 21 | 6 | 5 | 2 | 1 |
| Validated (paper's 234) | 14 | 6 | 5 | 2 | 1 |

Findings: findings 63, fixed 48, no_change 5, skipped 0, errors 6

| Instance | crfix | stock | crfix (validated) | stock (validated) | findings fixed / total | history threads |
|---|---:|---:|---:|---:|---:|---:|
| `PrefectHQ__prefect-14313@d428713` | 1/6 | 1/6 | 1/2 | 1/2 | 8/10 | 143 |
| `ansible__ansible-51415@fb988f5` | 0/2 | 0/2 | 0/1 | 0/1 | 4/6 | 33 |
| `huggingface__diffusers-792@90385bb` | 1/2 | 0/2 | 1/1 | 0/1 | 4/6 | 85 |
| `matplotlib__matplotlib-17892@cb25841` | 0/1 | 0/1 | 0/1 | 0/1 | 4/5 | 70 |
| `pandas-dev__pandas-14737@8e4adbb` | 1/4 | 0/4 | 1/4 | 0/4 | 8/9 | 70 |
| `python-telegram-bot__python-telegram-bot-4168@96ca73d` | 1/2 | 1/2 | 1/1 | 1/1 | 6/7 | 218 |
| `qutebrowser__qutebrowser-3590@872cff2` | 1/1 | 1/1 | 1/1 | 1/1 | 4/6 | 193 |
| `saleor__saleor-5611@a2d5871` | 0/1 | 0/1 | 0/1 | 0/1 | 4/5 | 113 |
| `scikit-learn__scikit-learn-9802@5c7da54` | 0/1 | 1/1 | 0/1 | 1/1 | 4/5 | 222 |
| `sympy__sympy-18605@a356458` | 1/1 | 1/1 | 1/1 | 1/1 | 2/4 | 92 |

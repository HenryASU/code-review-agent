# Track B full run: final numbers (`claude-sonnet-4-6-claude-code-full`)

Subscription backend (`claude -p`), `claude-sonnet-4-6`, review history (up to 30 earlier PRs) and PR context,
20-turn cap. 182 of 184 cases (posthog-7569 and skypilot-3017 have no pullable image). scipy-20393 hit the
1800 s install timeout and counts as a crfix failure (stock also 0 there).

| Tests | n | crfix | stock | crfix better | stock better | sign p | 95% bootstrap CI (points) |
|---|---:|---:|---:|---:|---:|---:|---|
| Validated (paper's 234) | 232 | 66 (28.4%) | 75 (32.3%) | 8 | 16 | 0.15 | -8.8 to +0.9 |
| All (released files) | 456 | 88 (19.3%) | 103 (22.6%) | 8 | 22 | 0.016 | -6.0 to -0.7 |

- Per-case mean: validated 29.0% vs 34.1%; all 25.3% vs 30.3%.
- Validated tests: both pass 56, crfix only 10, stock only 19, neither 147. Both 0 on 95 cases.
- Subsets (validated): our 50 cases 20/61 vs 22/61; other 132 cases 46/171 vs 53/171; pilot's 10 cases 5/14 vs 5/14 (pilot run had 6/14).
- Our 50 cases, API run (no history) vs full run (history): 24 vs 25 of 115 on all tests; 5 cases changed
  (sentry-71942 up after the dotted-name fix; dvc-2596, airflow-32366 up; pandas-23480, matplotlib-26151 down).
- Comments: 1,315. Fixed 1,055 (80.2%), no change 62, gave up 150 (11.4%), other 48 (43 judge-rejected final attempt, 5 skipped).
  Gave up: Python 10.4% (110/1,062), other files 15.8% (40/253).
- Tool calls: read_file 3,479, search_code 1,829, find_definition 243, find_references 17, search_review_history 87.
- Time: 58.3 h total, median 13.7 min per case. Tokens priced at API list price: about $145 ($0.79 per case); not billed (subscription).
- Validated losses (16): 12 had at least one gave-up comment (vs 100 of 182 cases overall); 4 had none
  (certbot-7270, matplotlib-26151, scikit-learn-9802, skypilot-569). Not hand-checked.

# Track B summary

```json
{
  "model": "claude-sonnet-4-6",
  "instances_planned": 20,
  "instances_done": 20,
  "tests": 52,
  "crfix_tests_passed": 10,
  "stock_tests_passed": 13,
  "crfix_mean_instance_rate": 0.3029411764705882,
  "stock_mean_instance_rate": 0.34338235294117647,
  "crfix_better": [],
  "stock_better": [
    "getsentry__sentry-71942@a4f03f3",
    "netbox-community__netbox-7662@7c147db",
    "sqlfluff__sqlfluff-865@9e69af8"
  ],
  "findings": 166,
  "findings_fixed": 131,
  "findings_no_change": 4,
  "findings_gave_up": 23,
  "findings_other_error": 0,
  "recorded_spend_usd": 61.0,
  "replay_parity": "0/0"
}
```

| Instance | Status | Tests | crfix | stock | Findings (fixed / no change / gave up) | Cost | Min |
|---|---|---:|---:|---:|---|---:|---:|
| `ManimCommunity__manim-482@f2fd3e3` | done | 1 | 0 | 0 | 6 (4 / 0 / 2) | $1.93 | 24.8 |
| `ansible__ansible-33909@d516d5b` | done | 1 | 0 | 0 | 14 (12 / 0 / 2) | $1.60 | 18.6 |
| `ansible__ansible-62373@30950ec` | done | 2 | 0 | 0 | 7 (0 / 0 / 0) | $0.00 | 0.9 |
| `deepset-ai__haystack-1413@fc3b61a` | done | 3 | 1 | 1 | 8 (8 / 0 / 0) | $0.86 | 11.1 |
| `frappe__frappe-13065@dfc23eb` | done | 1 | 1 | 1 | 10 (8 / 1 / 1) | $1.67 | 22.6 |
| `getsentry__sentry-71942@a4f03f3` | done | 4 | 0 | 1 | 8 (4 / 1 / 3) | $2.09 | 26.7 |
| `huggingface__datasets-586@034c1c0` | done | 1 | 1 | 1 | 11 (10 / 0 / 1) | $1.18 | 14.1 |
| `keephq__keep-100@6a8be21` | done | 2 | 1 | 1 | 9 (7 / 0 / 1) | $1.24 | 15.3 |
| `langflow-ai__langflow-918@c710c1c` | done | 1 | 0 | 0 | 6 (5 / 0 / 1) | $1.23 | 16.0 |
| `netbox-community__netbox-7662@7c147db` | done | 17 | 1 | 2 | 15 (15 / 0 / 0) | $1.47 | 17.7 |
| `networkx__networkx-5305@072b960` | done | 3 | 2 | 2 | 10 (9 / 0 / 1) | $1.69 | 20.6 |
| `numba__numba-4282@a062e23` | done | 1 | 0 | 0 | 5 (4 / 1 / 0) | $0.41 | 5.9 |
| `pandas-dev__pandas-34933@de64663` | done | 1 | 1 | 1 | 8 (6 / 0 / 2) | $1.27 | 15.8 |
| `pandas-dev__pandas-35284@644bdf7` | done | 1 | 1 | 1 | 6 (5 / 0 / 1) | $0.36 | 4.7 |
| `pandas-dev__pandas-42635@59d4145` | done | 3 | 0 | 0 | 6 (5 / 0 / 1) | $0.80 | 11.5 |
| `python__mypy-6803@8e6a9b8` | done | 2 | 1 | 1 | 7 (5 / 1 / 1) | $1.78 | 20.9 |
| `scipy__scipy-20393@c92a476` | done | 1 | 0 | 0 | 9 (8 / 0 / 1) | $0.75 | 11.2 |
| `skypilot-org__skypilot-1144@36893af` | done | 4 | 0 | 0 | 6 (6 / 0 / 0) | $0.50 | 6.3 |
| `skypilot-org__skypilot-4067@ff528a5` | done | 1 | 0 | 0 | 10 (8 / 0 / 2) | $1.52 | 18.3 |
| `sqlfluff__sqlfluff-865@9e69af8` | done | 2 | 0 | 1 | 5 (2 / 0 / 3) | $2.46 | 31.3 |

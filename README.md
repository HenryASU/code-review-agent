# crfix — fix what the reviewer meant

AI code-review fixers often land on the right lines and still get the fix wrong:

| Failure mode | Example | What went wrong |
|---|---|---|
| **Symptom patching** | Payloads get truncated → bump `max_length=512` to `4096` | The column stores structured JSON; the type is wrong, not the size |
| **Intent drift** | "Use `trigsimp()` instead of `simplify()`" → change `Float(9.81)` to `Rational` | A real-looking fix to a different problem than the one asked |

**Approach.** Ground the model in (1) a **repo map** from SCIP or LSP-style analysis and (2) **past PR review threads with the changes that resolved them**. Then make "what was asked" an explicit contract that every candidate fix is checked against.

## Pipeline

```
review comment
   │
   ├─► ground     repo map: symbols on the commented lines → definitions, cross-file references   (crfix/repomap)
   ├─► retrieve   past review threads + resolving diffs, BM25 with same-file/dir boost              (crfix/history)
   ├─► interpret  ReviewerIntent: requested action, must_introduce / must_remove, out_of_scope       (structured output)
   ├─► fix        tool-using agent: read_file, search_code, find_definition, find_references,
   │              search_review_history → submit_fix_plan(root_cause, why_not_symptom_fix, edits)
   │                 └─ submission runs deterministic checks; failures go back to the agent in-loop
   └─► judge      reviewer-perspective verdict (addresses_request / fixes_root_cause / scope_ok)
                     └─ rejected → retry with the judge's feedback
```

Deterministic checks ([crfix/checks.py](crfix/checks.py)):
- `edits_apply`: every edit's `old` text matches exactly once.
- `addresses_commented_code`: at least one edit is near the comment or in a file that defines its symbols.
- `introduces:X` / `removes:X`: APIs the reviewer named are actually added or removed. Matching respects word boundaries, so `nsimplify` does not count as `simplify`. A bare name also matches when it is qualified (`JSONField` matches `fields.JSONField`).
- `not_just_a_limit_bump`: fails when the only change is to numeric constants.
- `tests_pass` (opt-in, `--test-cmd`): runs the given command on a scratch copy of the patched repo. It fails only on a regression, meaning the suite passed before the fix and fails after it. It runs only after every other check has passed.

The agent can also conclude that a comment needs **no code change** (`outcome: "no_change"` with a `no_change_reason`). That conclusion has its own checks: the reason must be non-empty, there must be no edits, and the reviewer must not have explicitly asked for something the file still lacks (`must_introduce`) or still contains (`must_remove`). The judge then evaluates the conclusion instead of a diff.

## Getting started

This section assumes nothing beyond a terminal. Steps 1–4 need **no API key and no network calls to a model**, so anyone on the team can run them on day one.

### 1. Prerequisites

| Need | Version | Check | Notes |
| --- | --- | --- | --- |
| Python | 3.10 or newer (3.13 and 3.14 tested) | `python3 --version` | On macOS, if `python3` or `git` says the Xcode license has not been accepted, run `sudo xcodebuild -license accept` or use Homebrew's `python3`. |
| git | any | `git --version` | |
| Claude Code, logged in | — | `claude --version` | For `crfix resolve` and `crfix eval` (step 5). The default `--backend claude-code` runs every model call through `claude -p` on your Claude subscription. `--backend api` calls the Messages API instead and needs `ANTHROPIC_API_KEY`. |
| `GITHUB_TOKEN` | — | | Only for `crfix harvest`. Without one, GitHub allows 60 requests per hour. |
| Docker | — | `docker info` | Only for the c-CRAB validation pass in `validation/`. crfix itself does not use it. |

### 2. Install

```bash
git clone https://github.com/HenryASU/code-review-agent.git
cd code-review-agent
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

On Windows, use `py -3 -m venv .venv` and `.venv\Scripts\pip install -e ".[dev]"`, and replace `.venv/bin/` with `.venv\Scripts\` in every command below.

The install pulls in `anthropic`, `pydantic`, `jedi` and `httpx`, and puts a `crfix` command at `.venv/bin/crfix`. You can run `source .venv/bin/activate` to call `crfix` and `pytest` without the prefix.

### 3. Check the install

```bash
.venv/bin/pytest -q
# 91 passed in ~7s
```

All tests are offline. The model is replaced by a scripted fake, and GitHub by a mock transport. If anything fails here, stop and report it: everything later depends on it.

### 4. See what crfix grounds a comment in (no API key)

`crfix context` runs the repo-map and review-history stages and prints exactly what the model would be given:

```bash
cd eval/fixtures
../../.venv/bin/crfix context --repo shop --file shop/models.py --line 16 \
    --comment "Provider payloads get cut off here and reconcile() blows up in json.loads."
```

Abridged output:

```
# repo map (jedi)
   ...
   16      provider_payload = fields.CharField(max_length=512)      <- the commented line, with ±12 lines
## symbols on commented lines
  shop.models.Order.provider_payload [statement] -> shop/models.py:16
  shop.fields.CharField [class] -> shop/fields.py:14
## references
  shop/payments.py:7  order.provider_payload = json.dumps(provider_response)
  shop/payments.py:12  payload = json.loads(order.provider_payload)
# precedents (4 threads indexed)
<thread pr="640" file="shop/models.py">
comment: Bumping max_length to 2048 here just moves the truncation point. ... it should be a JSONField.
```

The cross-file `json.dumps` / `json.loads` references and PR 640's precedent are the evidence that the right fix is a type change, not a bigger `max_length`.

Arguments shared by `context` and `resolve`:

| Flag | Meaning |
| --- | --- |
| `--repo PATH` | Repository root. Default: the current directory. |
| `--file PATH` | Repo-relative path of the commented file. |
| `--line N` / `--end-line N` | 1-indexed line, or range, the comment is anchored to. |
| `--comment TEXT` | The review comment. Use `-` to read it from stdin. |
| `--history FILE` | Review-history JSONL. Default: `<repo>/history.jsonl` if it exists. |
| `--scip FILE` | `scip print --json` output. Default: `<repo>/index.scip.json` if it exists, otherwise Jedi. |

### 5. Propose a fix (uses your Claude subscription, or an API key with `--backend api`)

```bash
# default: --backend claude-code (Claude Code must be logged in). For the API instead:
# export ANTHROPIC_API_KEY=sk-ant-... and add --backend api
../../.venv/bin/crfix resolve --repo physics --file physics/kinematics.py --line 9 \
    --comment "Use trigsimp() here instead of simplify()"
```

This prints the extracted request, root cause, check results, judge verdict and a unified diff. Nothing is written to disk unless you add `--apply`. Even then, crfix writes only when every check passed and the judge accepted the fix. Useful flags:

| Flag | Default | Meaning |
| --- | --- | --- |
| `--apply` | off | Write the accepted fix to the repo. |
| `--json` | off | Print the full `Resolution` (intent, context, checks, verdict, diff) as JSON. |
| `--test-cmd CMD` | off | Run `CMD` on a scratch copy of the patched repo. A regression is fed back to the agent (see Checks above). |
| `--test-timeout S` | 900 | Seconds allowed for each test run. |
| `--attempts N` | 2 | Fix attempts, counting retries after a judge rejection. |
| `--no-history` / `--no-repo-map` / `--no-judge` | off | Turn off a stage, for ablations. |
| `--model` / `--effort` | `claude-opus-5` / `high` | Model and effort level. |

Exit codes: `0` means the fix was accepted, `2` means it was not (checks or judge), and `1` means a usage error such as a missing file or credential.

### 6. Using it on a real repository

```bash
# 1. Review history from merged PRs (needs GITHUB_TOKEN for more than a handful of PRs).
#    Re-running into the same file only adds threads that are not stored yet.
crfix harvest owner/repo --out /path/to/repo/history.jsonl --limit 200

# 2. Optional: a SCIP index. Without one, crfix uses Jedi for Python.
scip-python index . --project-name repo && scip print --json index.scip > index.scip.json

# 3. Resolve a comment
crfix resolve --repo /path/to/repo --file pkg/mod.py --line 42 --comment "..." --test-cmd "pytest -x -q tests/unit"
```

`harvest` pairs each review thread with the patch to the same file in the first later commit of the PR. "Later" means after the commit the reviewer commented on, in PR order. That patch approximates "what resolved it."

Repositories that keep their package under `src/` or `lib/` (ansible, for example) are detected automatically, so names resolve as `ansible.x` rather than `lib.ansible.x`.

### Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `crfix: no Anthropic API credential found` | `ANTHROPIC_API_KEY` is not set in this shell. Only `resolve` and `eval` need it. |
| `crfix: the Anthropic API rejected the credential` | The key is wrong or revoked. |
| `crfix: file not found: ...` | `--file` is relative to `--repo`. Check that both point where you think. |
| `context` shows no symbols | The commented line is a string or docstring. Jedi finds names only in code. This is expected (for example torchvision-4457 in `validation/`). |
| `ModuleNotFoundError: crfix` | Run the copy inside `.venv`, or `source .venv/bin/activate`. |
| A test that passed before now fails | Do not work around it. It is a regression. Report it with the `pytest` output. |

## Evaluation

To run crfix on the c-CRAB benchmark (184 real pull requests, scored by hidden tests) on a Claude subscription, follow [HANDOFF.md](HANDOFF.md).


[eval/cases.json](eval/cases.json) pins one case per failure mode, backed by small fixture repos with review history. The history includes distractors, for example a past PR where raising `max_length` *was* the right call. Each case runs under ablation variants:

```bash
crfix eval --variants full,no_history,no_repo_map,baseline --out results.json
```

| variant | repo map | history | intent stage | judge |
|---|---|---|---|---|
| `full` | ✓ | ✓ | ✓ | ✓ |
| `no_history` | ✓ | – | ✓ | ✓ |
| `no_repo_map` | – | ✓ | ✓ | ✓ |
| `baseline` | – | – | – | – |

The scorer ([crfix/evaluate.py](crfix/evaluate.py)) is deterministic over the diff. It labels each result `resolved`, `symptom_patch`, or `intent_drift`, plus `preferred` when the fix matches the project's precedent (for example `JSONField` over `TextField`).

## Layout

```
crfix/
  models.py        ReviewComment, ReviewerIntent, FixPlan, Verdict, Resolution
  repomap/         RepoIndex interface; ScipIndex (scip print --json), JediIndex (LSP-equivalent)
  history/         HistoryStore (JSONL + BM25), GitHubHarvester
  prompts.py       stage prompts
  llm.py           Anthropic SDK wrapper: structured parse + tool loop ending in a validated submission
  checks.py        deterministic intent / symptom checks, in-memory edit application, diffs
  pipeline.py      Resolver (stages + ablation Config)
  evaluate.py      scorer and ablation runner
  cli.py           crfix context | resolve | harvest | eval
eval/              cases + fixture repos with review history
tests/             offline tests (fake Anthropic client for the tool loop)
validation/        c-CRAB validation pass: scripts, raw results, edge-case report (see validation/README.md)
```

## Model

Claude Opus 5 (`claude-opus-5`) with adaptive thinking. Effort is configurable with `--effort` (default `high`). Server-side refusal fallbacks are on (`fallbacks: "default"`).

## Next steps

- Grow the eval set from real merged PRs: take a harvested thread, revert the resolving commit, and score against the actual fix. Report results per failure mode.
- Build SCIP indexes for non-Python repos (`scip-typescript`, `scip-java`). The `ScipIndex` backend is language-agnostic.
- Add embedding retrieval next to BM25 for paraphrased review comments.
- Run the project's tests inside the c-CRAB Docker image rather than on the host (`--test-cmd` currently runs locally).

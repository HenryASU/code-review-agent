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
- `introduces:X` / `removes:X`: APIs the reviewer named are actually added or removed. Matching respects word boundaries, so `nsimplify` does not count as `simplify`.
- `not_just_a_limit_bump`: fails when the only change is to numeric constants.
- `tests_pass` (opt-in, `--test-cmd`): runs the given command on a scratch copy of the patched repo. It fails only on a regression, meaning the suite passed before the fix and fails after it. It runs only after every other check has passed.

The agent can also conclude that a comment needs **no code change** (`outcome: "no_change"` with a `no_change_reason`). That conclusion has its own checks: the reason must be non-empty, there must be no edits, and the reviewer must not have explicitly asked for something the file still lacks (`must_introduce`) or still contains (`must_remove`). The judge then evaluates the conclusion instead of a diff.

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest                       # 37 offline tests, no API key needed

# See the grounding for a comment (no API calls)
cd eval/fixtures
../../.venv/bin/crfix context --repo shop --file shop/models.py --line 16 \
    --comment "Provider payloads get cut off here and reconcile() blows up in json.loads."

# Propose a fix (needs ANTHROPIC_API_KEY or `ant auth login`)
../../.venv/bin/crfix resolve --repo physics --file physics/kinematics.py --line 9 \
    --comment "Use trigsimp() here instead of simplify()"          # add --apply to write it
```

### Using it on a real repository

```bash
# 1. Review history from merged PRs (set GITHUB_TOKEN)
crfix harvest owner/repo --out /path/to/repo/history.jsonl --limit 200

# 2. Optional: a SCIP index (otherwise Jedi is used for Python)
scip-python index . --project-name repo && scip print --json index.scip > index.scip.json

# 3. Resolve a comment
crfix resolve --repo /path/to/repo --file pkg/mod.py --line 42 --comment "..."
```

`harvest` pairs each review thread with the patch to the same file in the first commit pushed after the comment. That approximates "what resolved it."

## Evaluation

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
```

## Model

Claude Opus 5 (`claude-opus-5`) with adaptive thinking. Effort is configurable with `--effort` (default `high`). Server-side refusal fallbacks are on (`fallbacks: "default"`).

## Next steps

- Grow the eval set from real merged PRs: take a harvested thread, revert the resolving commit, and score against the actual fix. Report results per failure mode.
- Build SCIP indexes for non-Python repos (`scip-typescript`, `scip-java`). The `ScipIndex` backend is language-agnostic.
- Add embedding retrieval next to BM25 for paraphrased review comments.
- Run the project's tests inside the c-CRAB Docker image rather than on the host (`--test-cmd` currently runs locally).

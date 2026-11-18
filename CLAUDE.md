# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# crfix

Resolves inline code-review comments by fixing what the reviewer meant, grounded in a repo map (SCIP/Jedi) and past PR review threads. See README.md for the pipeline and CLI flags; NEXT_STEPS.md for current status (nothing that calls a live model has been verified yet) and the validation plan; validation/README.md for c-CRAB validation results.

## Commands
- Env: `.venv/` (Homebrew Python 3.14). System `python3`/`git` are blocked until the Xcode license is accepted — use `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/crfix`.
- Install: `.venv/bin/pip install -e '.[dev]'`
- Tests (offline, no API key): `.venv/bin/pytest -q`. Single test: `.venv/bin/pytest -q tests/test_checks.py::test_name` (or `-k pattern`). No linter configured.
- Grounding demo (offline): `cd eval/fixtures && ../../.venv/bin/crfix context --repo shop --file shop/models.py --line 16 --comment "..."`
- Live eval (needs ANTHROPIC_API_KEY or `ant auth login`; costs money): `.venv/bin/crfix eval --variants full,baseline`

## Architecture
- `pipeline.Resolver.resolve` orchestrates: `ground` (repo map) → `retrieve` (history BM25) → `interpret` (`LLM.parse` → `ReviewerIntent`) → fix loop (`LLM.run_tools` ending in `submit_fix_plan` → `FixPlan`) → `judge` (`Verdict`). Judge rejection feeds `verdict.reasoning` back as `feedback` for the next attempt; if a retry raises `LLMError`, the previous attempt is kept.
- `LLM.run_tools` (`crfix/llm.py`) is a generic tool loop: submission is schema-validated, then passed to the `validate` callback (defined inside `Resolver.resolve`), which runs `checks.run_checks` / `checks.check_no_change` and returns failures as an error string → model revises. `validate` records `diff`/`checks` as side state, so the loop returns immediately on first accepted submission.
- Agent tools are built in `Resolver.tools()` and gated by `Config` (`find_definition`/`find_references` need `use_repo_map`; `search_review_history` needs `use_history` and a non-empty store). Tool handlers raising `OSError`/`ValueError`/`KeyError` become tool errors, not crashes.
- `repomap.open_index` picks `ScipIndex` when `<repo>/index.scip.json` (or `--scip`) exists, else `JediIndex`. Both implement `RepoIndex` (`repomap/base.py`).
- `history/`: `HistoryStore` = JSONL + BM25 with same-file/dir boost; `GitHubHarvester` builds it from merged PRs (`crfix harvest`).
- Pydantic models in `models.py` are both LLM output schemas and the `Resolution` JSON output; `llm.inline_refs` flattens their `$defs` for tool schemas.
- `evaluate.py`: deterministic diff scorer (`resolved` / `symptom_patch` / `intent_drift` / `preferred`) + ablation runner over `VARIANTS`.

## Testing
- No test hits the network. `tests/test_pipeline.py` has `ScriptedLLM` and `FakeMessages` (fake Anthropic client) for driving the tool loop; GitHub is mocked via an httpx transport.
- `tests/conftest.py` fixtures `shop` / `physics` copy `eval/fixtures/*` into `tmp_path` — use them rather than editing fixtures in place.

## Conventions
- Model defaults live in `crfix/llm.py` (`claude-opus-5`, adaptive thinking, `fallbacks: "default"`). Don't add `budget_tokens`, `temperature`, or assistant prefill — rejected on this model.
- Every pipeline stage must stay switchable in `pipeline.Config` so ablations in `evaluate.VARIANTS` keep working.
- Deterministic checks (`checks.py`) run inside the agent loop; a failing check is returned to the model as a tool error, not raised.
- Eval fixtures are tiny stand-in repos (no Django/SymPy dependency). Line numbers in `eval/cases.json` and tests are load-bearing — update both if you edit a fixture.
- CLI exit codes: `0` fix accepted, `2` not accepted (checks/judge), `1` usage/credential error.

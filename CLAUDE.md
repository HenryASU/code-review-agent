# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# crfix

Resolves inline code-review comments by fixing what the reviewer meant, grounded in a repo map (SCIP/Jedi) and past PR review threads. See README.md for the pipeline and CLI flags; NEXT_STEPS.md for status and the progress log (Track B results, crfix v2); validation/README.md for c-CRAB validation results.

**Working branch: `subscription-backend`.** Full-run instructions for another machine: `HANDOFF.md`. All ongoing work happens here, not on `main`. It combines `main`'s QA pass with crfix v2 + Track B results (`claude/kind-fermat-38hl3l`) and adds the subscription backend.

## Commands
- Env: `.venv/` (Homebrew Python 3.14). System `python3`/`git` are blocked until the Xcode license is accepted — use `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/crfix`.
- Install: `.venv/bin/pip install -e '.[dev]'`. On this Mac something re-sets the macOS `hidden` flag on files in `.venv/` (iCloud-synced Documents), and Python 3.14 skips hidden `.pth` files, so `import crfix` fails outside the repo root. Prefix commands with `PYTHONPATH=<repo root>` (pytest from the repo root is unaffected).
- Tests (offline, no API key): `.venv/bin/pytest -q`. Single test: `.venv/bin/pytest -q tests/test_checks.py::test_name` (or `-k pattern`). No linter configured.
- Grounding demo (offline): `cd eval/fixtures && ../../.venv/bin/crfix context --repo shop --file shop/models.py --line 16 --comment "..."`
- Live runs default to `--backend claude-code`: `claude -p` on the Claude subscription, no API key, no per-token cost (usage limits apply). `--backend api` needs ANTHROPIC_API_KEY and costs money.
  - `cd eval/fixtures && ../../.venv/bin/crfix resolve --backend claude-code --model claude-sonnet-4-6 --repo physics --file physics/kinematics.py --line 9 --comment "Use trigsimp() here instead of simplify()"`
  - Track B: `validation/run_trackb.py ... --backend claude-code` writes to `results/trackb/<model>-claude-code[-tag]/`, kept apart from API runs.

## Architecture
- `pipeline.Resolver.resolve` orchestrates: `ground` (repo map) → `retrieve` (history BM25) → `interpret` (`LLM.parse` → `ReviewerIntent`) → fix loop (`LLM.run_tools` ending in `submit_fix_plan` → `FixPlan`) → `judge` (`Verdict`). Judge rejection feeds `verdict.reasoning` back as `feedback` for the next attempt; if a retry raises `LLMError`, the previous attempt is kept.
- `LLM.run_tools` (`crfix/llm.py`) is a generic tool loop: submission is schema-validated, then passed to the `validate` callback (defined inside `Resolver.resolve`), which runs `checks.run_checks` / `checks.check_no_change` and returns failures as an error string → model revises. `validate` records `diff`/`checks` as side state, so the loop returns immediately on first accepted submission.
- Agent tools are built in `Resolver.tools()` and gated by `Config` (`find_definition`/`find_references` need `use_repo_map`; `search_review_history` needs `use_history` and a non-empty store). Tool handlers raising `OSError`/`ValueError`/`KeyError` become tool errors, not crashes.
- Two interchangeable LLM backends, chosen by `llm.make_llm(backend, ...)`: `llm.LLM` (Messages API) and `claude_code.ClaudeCodeLLM` (`claude -p`). The latter runs `parse` via `--json-schema`, and `run_tools` by serving the tools + submission tool from an in-process MCP server (localhost HTTP) to Claude Code; it disables built-in tools/settings/CLAUDE.md, strips ANTHROPIC_API_KEY from the child env, kills the child on first accepted submission, and enforces `max_input_tokens` from streamed usage. Any new pipeline LLM call must work on both backends.
- `repomap.open_index` picks `ScipIndex` when `<repo>/index.scip.json` (or `--scip`) exists, else `JediIndex`. Both implement `RepoIndex` (`repomap/base.py`).
- `history/`: `HistoryStore` = JSONL + BM25 with same-file/dir boost; `GitHubHarvester` builds it from merged PRs (`crfix harvest`).
- Pydantic models in `models.py` are both LLM output schemas and the `Resolution` JSON output; `llm.inline_refs` flattens their `$defs` for tool schemas.
- `evaluate.py`: deterministic diff scorer (`resolved` / `symptom_patch` / `intent_drift` / `preferred`) + ablation runner over `VARIANTS`.

## Testing
- No test hits the network. `tests/test_claude_code.py` drives `ClaudeCodeLLM` with a fake `claude` executable that speaks MCP. `tests/test_pipeline.py` has `ScriptedLLM` and `FakeMessages` (fake Anthropic client) for driving the tool loop; GitHub is mocked via an httpx transport.
- `tests/conftest.py` fixtures `shop` / `physics` copy `eval/fixtures/*` into `tmp_path` — use them rather than editing fixtures in place.

## Conventions
- Model defaults live in `crfix/llm.py` (`claude-opus-5`, adaptive thinking, `fallbacks: "default"`; the fix loop uses `effort`, the one-shot intent/judge calls `parse_effort`, default `medium`). On the claude-code backend one-shot calls run with `DISABLE_PROMPT_CACHING=1` (Claude Code's 1-hour cache writes cost 2x input and are never read back there). Don't add `budget_tokens`, `temperature`, or assistant prefill — rejected on this model.
- Every pipeline stage must stay switchable in `pipeline.Config` so ablations in `evaluate.VARIANTS` keep working.
- Deterministic checks (`checks.py`) run inside the agent loop; a failing check is returned to the model as a tool error, not raised.
- Eval fixtures are tiny stand-in repos (no Django/SymPy dependency). Line numbers in `eval/cases.json` and tests are load-bearing — update both if you edit a fixture.
- CLI exit codes: `0` fix accepted, `2` not accepted (checks/judge), `1` usage/credential error.

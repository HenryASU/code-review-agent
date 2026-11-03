# Next steps

Status and plan as of 2026-11-03. Written so a fresh session — local or cloud — can pick this up without prior context. See `README.md` for how the pipeline works and `CLAUDE.md` for conventions.

## Where this stands in one paragraph

The `crfix` prototype is complete and passes 28 offline tests, but **every test runs against fixtures or a fake client — nothing that calls a live model has ever run.** Separately, we confirmed that the benchmark the team wants to use (c-CRAB) measures review quality rather than fix quality, which changes how the work should be positioned. The immediate job is a small validation pass that closes the live-model gap and produces two reportable numbers. The plan for that is `crfix_validation_runbook_rev2.pdf` in this repo.

## What exists, and what is actually verified

| Component | Verified offline | Never run |
| --- | --- | --- |
| `crfix/repomap/` — SCIP + Jedi backends | Yes, on both fixtures | SCIP against real `scip print --json` output |
| `crfix/history/store.py` — BM25 retrieval | Yes, retrieves the right precedent | — |
| `crfix/history/github.py` — PR harvester | — | Everything; never hit the GitHub API |
| Intent stage | — | Needs a live model |
| Fix agent tool loop | Loop logic, against a fake client | Needs a live model |
| `crfix/checks.py` — deterministic guards | Yes, 8 tests, both failure modes caught | — |
| Judge stage | Retry wiring only | The judgment itself |
| `crfix/evaluate.py` — scorer + ablations | Yes, on synthetic diffs | Against real instances |

Everything that does not call a model is tested. Nothing that calls a model has run.

## What we learned about c-CRAB

c-CRAB is real: *Code Review Agent Benchmark*, [arXiv:2603.23448](https://arxiv.org/abs/2603.23448), harness at [c-CRAB-Benchmark/dataset](https://github.com/c-CRAB-Benchmark/dataset). 184 instances, 234 hidden tests, one Docker image per PR, execution-only scoring, effectively Python-only, and **no licence file on the dataset repo**.

Three things follow, and they are why the runbook was revised:

1. **It benchmarks review agents, not fix agents.** The tool under test produces review comments; a separate fixed coding agent (Claude Code) revises the patch; then the hidden tests run. The fixer is a replaceable slot — `agent_resolver.py` / `run_batch_agent_resolution.py` — and that slot is exactly what `crfix` is.
2. **CodeRabbit is wired into the harness but has never been reported.** `run_batch_baselines.py` carries `TOOL_CHOICES` including `"coderabbit"`, plus `run_coderabbit()` and `parse_coderabbit_output()`, yet the released results cover only PR-Agent, Devin, Claude Code and Codex, and the paper never mentions CodeRabbit. Filling that gap is a low-risk contribution.
3. **The benchmark discards the cases where fixing is hard.** Its construction funnel drops from 339 to 184 instances because the fix agent could not resolve the comment *even when handed the human review*. Those 155 instances are what `crfix` is built for.

**Do not claim the paper names a fix-judgment gap — it does not.** Its "quality gate" language is about reviews and is presented as a delivered contribution. The citation that does support this project is its line that repository-specific context is the likely missing ingredient.

## The plan

Full detail in `crfix_validation_runbook_rev2.pdf`. In outline:

| Step | What | Needs |
| --- | --- | --- |
| 0 | Orientation: map the repo, run the offline suite | nothing |
| 1 | **Docker image availability** — settles the project's scope | Docker |
| 2 | Stock harness smoke test, one instance | Docker + Claude subscription |
| 3 | Choose an 8–10 instance subset, pin one model | — |
| 4–6 | Intent, Fix agent and Judge stages in isolation | **Anthropic API key** |
| 7 | Collect both review sets across the whole subset | CodeRabbit auth |
| 8 | Run both resolvers over both review sets (the 2×2) | API key |
| 9 | Compare and report | — |

Step 8 fills a grid rather than comparing two tracks head to head, because changing the review source and the resolver at once makes any difference unattributable:

| Same 8–10 instances | Stock resolver | `crfix` resolver |
| --- | --- | --- |
| Claude Code reviews | baseline | **Track B** — the grounding effect |
| CodeRabbit reviews | **Track A** — the new number | both changes at once |

## Immediate next actions

1. **Decide who provides an Anthropic API credential.** This blocks Steps 4–6 and 8. `crfix/llm.py` constructs `anthropic.Anthropic()`, which needs `ANTHROPIC_API_KEY` or an `ant auth login` profile — a Claude subscription will not drive it. The stock c-CRAB resolver is different: it mounts `~/.claude/.credentials.json` into the container, so Step 2 does run on a subscription.
2. **Install Docker and run Step 1.** This is the single largest risk. If the prebuilt images do not pull, rebuilding 184 environments is a different project. Worth doing before anything else, and it needs no API key.
3. Run Steps 0–3. None of them need an API key, and they settle whether the harness works at all.
4. Decide the four open questions below with the team.

## Known gaps in `crfix` itself

- **No "no change needed" outcome.** `FixPlan` always carries edits, so the pipeline cannot conclude that a comment warrants no change. Needed before we can claim anything about reducing comment noise.
- **No test execution as a check.** Our guards are static; c-CRAB's gate is execution-based. Running the project's own tests on the patched tree is the natural bridge and would make our checks comparable to the benchmark's.
- **Python only in practice.** The SCIP backend is language-agnostic by design but has only been exercised on hand-written JSON. Not currently blocking, since c-CRAB is effectively Python-only.

## Open questions for the team

1. Who pays for the API credential, and what spend limit?
2. Does anyone have a CodeRabbit account for the Track A run?
3. Are we comfortable building on a dataset with no licence file? Worth emailing the authors.
4. What counts as success for Track B on 8–10 instances? A single instance moves the rate by about ten points, so agree the bar before seeing the numbers.

## Unverified — do not put in a submission without checking

- The paper's per-tool pass rates (Claude Code 32.1%, Devin 24.8%, PR-Agent 23.1%, Codex 20.1%).
- The claim that 82% of c-CRAB's tests are structural rather than behavioural.
- CodeRabbit's free-tier limits (reportedly 3 reviews per hour per account).
- Whether the prebuilt Docker images actually pull — this is Step 1.

## Environment notes

`.venv/` is gitignored, so a fresh checkout needs:

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q          # expect 28 passed
```

A cloud session will not have Docker or the Claude credentials file, so Steps 1, 2 and 7 are local-only. Steps 0, 3 and the `crfix` code work anywhere.

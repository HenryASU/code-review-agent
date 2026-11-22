# Next steps

Status and plan as of 2026-11-03 (updated after the first validation session, the same day). Written so a fresh session — local or cloud — can pick this up without prior context. See `README.md` for how the pipeline works and `CLAUDE.md` for conventions.

## Where this stands in one paragraph

The `crfix` prototype is complete and passes 76 offline tests, but **every test runs against fixtures or a fake client — nothing that calls a live model has ever run.** Separately, we confirmed that the benchmark the team wants to use (c-CRAB) measures review quality rather than fix quality, which changes how the work should be positioned. The immediate job is a small validation pass that closes the live-model gap and produces two reportable numbers. The plan for that is `crfix_validation_runbook_rev2.pdf` in this repo. Steps 0 and 3 are done. Step 1 is half done: the registry side is confirmed, but the actual pull is still open. Results are in [`validation/README.md`](validation/README.md).

## What exists, and what is actually verified

| Component | Verified offline | Never run |
| --- | --- | --- |
| `crfix/repomap/` — SCIP + Jedi backends | Yes, on both fixtures. **Jedi also on the 10 real subset repos**: 9/10 produce symbols, and 4 real-code failures were fixed (`validation/EDGE_CASES.md`) | SCIP against real `scip print --json` output (installing the tools was refused in the cloud session) |
| `crfix/history/store.py` — BM25 retrieval | Yes, retrieves the right precedent | — |
| `crfix/history/github.py` — PR harvester | Yes, against a mock GitHub (pagination, deleted users, rebase-safe pairing, caching). **One live run** against this repo: auth and pagination work, 0 threads | A repo with real review traffic |
| Intent stage | — | Needs a live model |
| Fix agent tool loop | Loop logic, against a fake client | Needs a live model |
| `crfix/checks.py` — deterministic guards | Yes, 17 tests: both failure modes, no-change guards, test-run check, qualified names, bad files, CRLF, path spellings | `tests_pass` against a real project suite |
| "No change needed" outcome | Checks + judge prompt wiring, scripted client | The model's actual use of it |
| Judge stage | Retry wiring only | The judgment itself |
| `crfix/evaluate.py` — scorer + ablations | Yes, on synthetic diffs | Against real instances |

Everything that does not call a model is tested. As of 2026-11-04, the Intent, Fix agent and Judge stages have also run live, on three real c-CRAB instances (Steps 4–6). The SCIP backend, the PR harvester and `--test-cmd` against a real suite are still unexercised.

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

## Progress log

**2026-11-03, cloud session** ([details](validation/README.md)):
- **Step 0 done.** 28/28 passed before changes. The entry point for each stage is recorded. No Anthropic credential resolves in the cloud session.
- **Step 1, registry side done.** Prebuilt images live at `ghcr.io/c-crab-benchmark/<slug>:latest`, where `<slug>` is the instance ID before the `@`, lowercased. Retag each one to `reviewbench/<slug>` for the harness. **182 of 184** Stage-4 manifests resolve anonymously; `PostHog__posthog-7569` and `skypilot-org__skypilot-3017` return 401. All 182 together are about 212 GB compressed (median 0.78 GB each). The pull itself failed in the cloud session, because its egress policy blocks the GHCR blob CDN (`pkg-containers.githubusercontent.com`). That is an environment limit, not a registry problem.
- **Step 3 done (provisional).** Ten instances were chosen deterministically, about 9.3 GB of images in total. The pinned model is `claude-opus-5` for both resolvers; pass `--model claude-opus-5` to the stock resolver. Re-select if any of the ten fails to pull.
- **Both crfix gaps closed.** There is now a "no change needed" outcome, and `--test-cmd` runs tests as a check. See "Known gaps" below.

**2026-11-03, cloud session 2** (QA pass; [edge-case report](validation/EDGE_CASES.md)):
- **Step 4 prep (no model).** Grounding ran on all 10 subset repos at their reviewed commits (`validation/ground_subset.py` → `results/step4prep_grounding.jsonl`). c-CRAB's `original_line` placed all 10 anchors exactly. Running on real code exposed and fixed Jedi crashes (sympy), missed multi-line statements (networkx), host-path leaks and false references from stdlib symbols (numpy), and `lib/` layouts (ansible).
- **Code review.** An independent review plus the real-repo runs produced 25 edge-case entries: 22 are fixed with tests, 1 is expected behaviour, 1 is an open static-analysis limit, and 1 is the live harvester run. Notable ones: the correct shop fix was being *rejected* because `fields.JSONField` did not count as `JSONField`; the scorer marked the natural trigsimp fix as drift; `--apply` wrote fixes the judge had rejected on scope.
- **Harvester.** Ran live for the first time (see the table above). Pairing is now rebase-safe, and re-harvesting no longer duplicates threads.
- **CLI.** A missing API key, model errors and missing files now print a one-line explanation instead of a traceback.
- **Tests.** 37 → 67, plus a CLI test module (there was none).
- **Still blocked here:** SCIP on real output (installing external tools was refused), Docker pulls, and everything that needs a model.

**2026-11-04, cloud session with an API key** ([details](validation/README.md)):
- **Steps 4–6 ran** on `claude-opus-5`, using `ansible-59946`, `python-telegram-bot-3514` and `numpy-12123`.
  - Step 4: 3/3 intents.
  - Step 5: 3/3 fixes accepted, each matching upstream's head → merged change in substance.
  - Step 6: 10/10 Judge verdicts as expected.
  - Spend: about 69k input and 17k output tokens.
- **Needs human sign-off** (runbook checkpoints 4–6) before Step 8. The two flagged caveats are in the details.
- **Found:** `checks._word` does not match `1.16` inside `v1.16`, so numpy's one in-loop rejection was probably a false positive.

**2026-11-04/05, Track B run** ([report](validation/report/crfix_test_results.pdf), [summary](validation/results/trackb/summary.md)):
- **Step 1 is done here.** The cloud environment can now reach the GHCR blob CDN.
- **The stock-resolver cell is already published.** c-CRAB ships Claude Code reviews and the stock resolver's scores (`claude-sonnet-4-6`) for all 184 instances. Track B therefore ran crfix only, pinned to `claude-sonnet-4-6`, through `validation/run_trackb.py`.
- **Scoring is trustworthy.** Re-scoring the published stock diffs reproduced the published scores on 10 of 10 instances.
- **Results:** 16 of 20 instances completed. crfix passed 8/24 hidden tests and the stock resolver 10/24. They tied on 14 instances, stock won 2, crfix won none. Spend: $51.65.
- **Main finding:** crfix gave up on 11 of 86 comments after 30 turns, and those comments used 66% of the spend. The usual cause is the literal `introduces` check, which rejects correct fixes that are worded differently (64 of 137 failed checks).
- **Fixed:** a Jedi crash in `JediIndex.symbols_in_range`.
- **Next:** loosen the `introduces` and `removes` checks, cap turns and tokens per comment, add prompt caching, then re-run the same 20 instances.
- **Unfinished, out of budget:** ColossalAI-4080, pandas-35974, pandas-55938, sqlglot-5284.

**2026-11-17, crfix v2 and final runs** (results in `validation/results/trackb/`, summaries `summary_v2.md`, `summary_final.md`, `summary_final_heldout20.md`):
- **crfix v2:** relaxed `introduces`/`removes` checks (count earlier fixes, match names inside quoted expressions, `v1.16` contains `1.16`), fix-loop caps (`max_fix_turns`, `max_fix_input_tokens`), and prompt caching. 42 offline tests pass.
- **v2 on the 20 development cases (12-turn cap):** crfix 9/32 vs stock 11/32, $0.87 per case (v1: $3.23). "Must add" rejections fell from 64 to 5. But 22 of 111 comments hit the 12-turn cap.
- **Final config (20-turn cap):**
  - 13 of 20 held-out cases (`heldout20.json`): crfix 8/38 vs stock 10/38.
  - 7 of 20 development cases: 7/9 vs 7/9.
  - Same score on 18 of these 20 cases; stock better on 2.
- **API credit ran out.** Five results hit by the credit error were moved to `excluded_credit_exhausted/`. The ablation (`--no-repo-map`) was not run.
- **The 155 dropped (hard) cases have no published Docker images** (all return 401), so they cannot be scored without building images.
- **Known gap:** some Claude Code reviews name files without their path (`ssh.py`). crfix skipped those comments: 8 comments, all in ansible-62373, a case where both fixers score 0.
- **Next:** write the final report from these numbers (the progress report is in `validation/report/progress_report/`).

**2026-11-18, local Mac, branch `subscription-backend`** (handoff: [`HANDOFF.md`](HANDOFF.md)):
- **Subscription backend.** `crfix/claude_code.py` runs every stage through `claude -p` on a Claude subscription; the fix loop's tools are served to Claude Code over an in-process MCP server. `--backend claude-code` is the default. Usage caps are waited out, not recorded as failures.
- **Step 1 done locally.** Images pull and run on Apple Silicon (amd64 under emulation). Stock replay reproduces the published score.
- **crfix now gets the inputs it was designed for.** Earlier Track B runs had an empty review history (effectively the `no_history` ablation) and no PR context. Now: review threads from up to 30 PRs merged before the reviewed PR was opened (no leakage), the PR title/description/diff, the commented diff hunk, and bare file names resolved.
- **c-CRAB scoring: 234 vs 458 tests.** The released per-instance results count 458 tests; the paper counts the 234 whose comment passed validation. Stock on the 234 is 75/234 = 32.1%, exactly the paper's Table 5. Results now carry both scores; headline the 234.
- **The 155 dropped cases are mostly unfair tests, not hard fixes.** c-CRAB's test generator sees the whole merged file, so tests can demand unrequested changes or exact text. LLM triage (`validation/triage_tests.py`, partial, 263/772 tests): aligned 26% of tests from the dropped cases vs 72% of the validated 234. Do not present the 155 as "difficult cases".
- **Martian's Code Review Bench** has CodeRabbit reviews but for 50 PRs with no overlap with c-CRAB and no tests; it can be cited for CodeRabbit's review quality, not used for Track A.
- **Next:** full 184-instance run on a Max account per `HANDOFF.md`; finish the triage; Track A still needs a CodeRabbit account.

## Immediate next actions

1. **Finish Step 1: actually pull one image.** Do it locally, or in a cloud environment whose network policy allows `pkg-containers.githubusercontent.com`. Start with `python-telegram-bot__python-telegram-bot-3514` (0.44 GB). The commands are in `validation/README.md`.
2. **Human sign-off on Steps 4–6** (`validation/results/step{4,5,6}_*.md`), then decide whether to fix the `_word` boundary issue before Step 8. An API key was available for Steps 4–6; confirm the same credential and spend limit cover Step 8.
   Previously: **Decide who provides an Anthropic API credential.** This blocked Steps 4–6 and 8. `crfix/llm.py` constructs `anthropic.Anthropic()`, which needs `ANTHROPIC_API_KEY` or an `ant auth login` profile — a Claude subscription will not drive it. The stock c-CRAB resolver is different: it mounts `~/.claude/.credentials.json` into the container, so Step 2 does run on a subscription.
3. Run Step 2 (stock harness smoke test) on a machine with Docker and the Claude subscription login.
4. Decide the four open questions below with the team.
5. Run SCIP for real, locally: `npm i -g @sourcegraph/scip-python`, then put the `scip` CLI from github.com/sourcegraph/scip/releases on PATH. Index one subset repo and compare `crfix context --scip` with the Jedi output in `results/step4prep_grounding.jsonl`.
6. Write the Step 8 adapter that lets crfix stand in for the stock resolver (`agent_resolver.py` / `run_batch_agent_resolution.py`). It is not started; it needs the Step 2 run to confirm the interface.

## Known gaps in `crfix` itself

- ~~No "no change needed" outcome.~~ **Done.** `FixPlan.outcome` is now `"edit"` or `"no_change"`, and `"no_change"` requires a `no_change_reason`. `check_no_change` rejects it when the reviewer explicitly asked for something the file still lacks or still contains, and the judge then judges the conclusion. In eval cases, `"no_change": true` expects an empty diff. It has not run against a live model yet.
- ~~No test execution as a check.~~ **Done for local runs.** `Config.test_command` (`crfix resolve --test-cmd …`) runs on a scratch copy of the patched repo, inside the loop and only after the static checks pass. It fails only on regressions: a suite that is red before the fix is reported but not enforced. **Still open:** running it inside the c-CRAB image instead of on the host, which the Step 8 adapter would need.
- **Python only in practice.** The SCIP backend is language-agnostic by design but has only been exercised on hand-written JSON.
- **Dynamic attributes** (ansible's generated `C.*` constants) resolve to the wrong place under static analysis. This is a known limit, not a bug. Not currently blocking, since c-CRAB is effectively Python-only.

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
.venv/bin/pytest -q          # expect 67 passed
```

A cloud session has the Docker binaries, and the daemon can be started with `dockerd &`, but the default network policy blocks the GHCR blob CDN, so image pulls fail. The session also has no Claude credentials file. Steps 1, 2 and 7 are therefore local-only, unless the environment's network policy allows `pkg-containers.githubusercontent.com`. In cloud sessions, keep the c-CRAB clone outside the repo and do not run its code there. Read its data files from scripts in `validation/`.

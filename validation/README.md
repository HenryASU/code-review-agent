# Validation pass — results so far

Raw outputs and scripts for `crfix_validation_runbook_rev2.pdf`. Every file in `results/` is named by the runbook step that produced it.

Steps 0, 1 (partly) and 3 ran on 2026-11-03 in a Claude Code cloud session with no Anthropic credential and an egress policy that blocks the GHCR blob CDN. Steps 4–6 ran on 2026-11-04 in a cloud session that had an API key for crfix's own stages. Steps 2 and 7–9 have not started.

## Step 0 — Orientation ✅

- Offline suite: **28 passed** before any change. After the second session the count is **67 passed**.
- Credential the Anthropic SDK would resolve here: **none**. `ANTHROPIC_API_KEY` is unset and there is no `ant auth login` profile. Steps 4–6 and 8 stay blocked on the Setup decision.
- Entry points confirmed in code:

| Stage | Entry point |
| --- | --- |
| Grounding (repo map) | `Resolver.ground(comment)`; CLI `crfix context` |
| History retrieval | `Resolver.retrieve(comment, context)` |
| Intent | `Resolver.interpret(comment, context, precedents_text)` → `LLM.parse(INTENT_SYSTEM, …, ReviewerIntent)`. No CLI path reaches it alone, so for Step 4, import it and call it. |
| Fix agent loop | `LLM.run_tools(…, submit_name="submit_fix_plan", submit_schema=FixPlan, validate=…)`, driven by `Resolver.resolve` |
| Checks | `checks.run_checks`, `checks.check_no_change`, `checks.run_tests` + `checks.regression_check` (all run inside `validate`) |
| Judge | `Resolver.judge(comment, intent, diff, plan)` |
| Whole pipeline | `Resolver.resolve(comment)`; CLI `crfix resolve` |

## Step 1 — Docker image availability ⚠️ registry OK, pull blocked here

- **Image naming**: images are at `ghcr.io/c-crab-benchmark/<slug>:latest`, where `<slug>` is the instance ID before the `@`, lowercased (for example `ghcr.io/c-crab-benchmark/python-poetry__poetry-4985`). The harness expects them locally as `reviewbench/<slug>` (`execution/container_runtime.get_docker_image_name`), so retag after each pull:
  ```bash
  docker pull ghcr.io/c-crab-benchmark/<slug>:latest
  docker tag  ghcr.io/c-crab-benchmark/<slug>:latest reviewbench/<slug>
  ```
- **Manifests**: [`check_images.py`](check_images.py) queried all 184 Stage-4 instances anonymously. **182 return a manifest (HTTP 200).** Two return 401, meaning they are missing or private: `PostHog__posthog-7569@db32271` and `skypilot-org__skypilot-3017@1f526ee`. Compressed sizes run from 0.42 GB to 7.1 GB, with a median of 0.78 GB; all 182 together are about **212 GB compressed**. → [`results/step1_image_manifest.jsonl`](results/step1_image_manifest.jsonl)
- **Pull**: all three attempts failed with **403 from this session's egress proxy** on `pkg-containers.githubusercontent.com`, the CDN that GHCR redirects blob downloads to. GHCR itself issued tokens and served manifests. This is a property of this environment, not of the images. → [`results/step1_pull_log.txt`](results/step1_pull_log.txt)
- **Still open**: an actual pull. Run it locally, or in a cloud environment whose network policy allows `pkg-containers.githubusercontent.com`. No local build was attempted, because nothing so far says one is needed.

## Step 3 — Validation subset ✅ (provisional until the images pull)

[`select_subset.py`](select_subset.py) picks the subset deterministically from the Stage-4 file. It keeps instances that have a resolvable image and exactly one reference comment on a `.py` file (130 qualify). It sorts those by the size of the patch under review, then by image size, and takes at most one instance per repository. → [`results/step3_subset.json`](results/step3_subset.json), which also holds each comment's text.

| Instance | Patch lines | Image MB | Difficulty | Commented file |
| --- | ---: | ---: | --- | --- |
| `sympy__sympy-19913@d466e06` | 3 | 627 | low | `sympy/printing/tests/test_pycode.py` |
| `ManimCommunity__manim-509@1cbc24f` | 3 | 648 | low | `manim/mobject/value_tracker.py` |
| `ansible__ansible-59946@fbe8544` | 4 | 706 | low | `lib/ansible/utils/display.py` |
| `networkx__networkx-7159@7e65b7d` | 4 | 768 | low | `networkx/readwrite/tests/test_gml.py` |
| `netbox-community__netbox-10171@249b8b0` | 6 | 629 | medium | `netbox/extras/tables/tables.py` |
| `pytorch__vision-4457@231054c` | 6 | 2036 | low | `torchvision/transforms/autoaugment.py` |
| `pandas-dev__pandas-23480@ab05b87` | 7 | 941 | low | `pandas/tests/test_multilevel.py` |
| `mlflow__mlflow-1658@3f53b0b` | 8 | 1819 | medium | `mlflow/store/local_artifact_repo.py` |
| `python-telegram-bot__python-telegram-bot-3514@d5c0a5c` | 11 | 441 | medium | `telegram/_utils/markup.py` |
| `numpy__numpy-12123@1c2abd3` | 13 | 679 | low | `numpy/lib/type_check.py` |

The 10 images total about 9.3 GB compressed. The runbook says to prefer instances whose images are *confirmed* to pull. Here a manifest is the only confirmation available, so re-run the selection if any of these fails to pull.

For Step 4, the comments with the most specific asks are `ansible-59946` ("keep the previous check also (make it an `and`)"), `python-telegram-bot-3514` and `numpy-12123`. `sympy-19913` and `pytorch__vision-4457` are GitHub `suggestion` blocks, which are near-trivial to apply. Keep them as a sanity floor, not as evidence.

**Pinned model for Step 8: `claude-opus-5`** for both resolvers. It is crfix's default, and `crfix/llm.py`'s request shape (adaptive thinking, `fallbacks: "default"`) is written for it. The stock resolver defaults to `claude-sonnet-4-6` (`run_agent_resolution.py:37`), so pass `--model claude-opus-5` to it explicitly. If the team prefers the cheaper model, pin both to that one instead and check that `crfix/llm.py`'s request is accepted. The only requirement is that both resolvers use the same model.

## Step 4 prep — grounding on the real subset repos ✅ (no model calls)

[`ground_subset.py`](ground_subset.py) fetches each instance's reviewed commit (depth 1, outside this repo). It places the comment, checking c-CRAB's `original_line` against the diff hunk, and runs crfix's Jedi grounding exactly as `crfix context` would. The checked-out code is only parsed, never executed. → [`results/step4prep_grounding.jsonl`](results/step4prep_grounding.jsonl), which holds the full `RepoContext` per instance.

| Instance | Symbols | Defs | Refs | Note |
| --- | ---: | ---: | ---: | --- |
| sympy-19913 | 4 | 4 | 12 | crashed Jedi before the fix (EDGE_CASES R1) |
| manim-509 | 4 | 3 | 12 | |
| ansible-59946 | 3 | 1 | 0 | `lib/` layout (R4); dynamic `C.*` constant (R6) |
| networkx-7159 | 1 | 1 | 12 | comment on a continuation line; 0 before statement widening (R2) |
| netbox-10171 | 9 | 3 | 12 | |
| vision-4457 | 0 | 0 | 0 | comment on a docstring line: expected (R5) |
| pandas-23480 | 4 | 4 | 12 | slowest, ~6–12 s |
| mlflow-1658 | 4 | 2 | 12 | |
| python-telegram-bot-3514 | 5 | 1 | 5 | |
| numpy-12123 | 5 | 0 | 0 | comment is about a warning string; only stdlib symbols, correctly not expanded (R3) |

All 10 anchors were placed exactly (`original_line` matched the hunk). Refs are capped at 12 (`MAX_LOCATIONS`). Whether this grounding is *useful* to the model is Step 4's question and needs a live model.

## Steps 4–6 — Intent, Fix agent and Judge in isolation ✅ ran · ⏳ awaiting human sign-off

All three stages ran against the live model (`claude-opus-5`, effort `high`, the pinned model) on the three instances README picked for Step 4: `ansible-59946`, `python-telegram-bot-3514` and `numpy-12123`. [`run_stages.py`](run_stages.py) drives crfix's own `Resolver` stages; it re-implements no prompt and no loop.

**Inputs.** Each repository was shallow-fetched at the commit under review (`commit_to_review.head_commit`), so the comment's `original_line` points at the commented line; this was checked by hand for all three. The comment text keeps only the reviewer's turns. The `@author:` replies ("Done.", "Thanks for fixing") were written after the fix and would leak it. No review history exists for these upstream projects, so retrieval returned no precedents and the history tool was off. These runs measure the repo map and the stages, not the history store. The repo map ran on Jedi.

**Reference fix.** "Upstream" below means the diff from `head_commit` to `merged_commit` on the commented file: what the project changed *in response to the comment*. The dataset's `merged_patch` is base → merged, so it also contains the PR's own changes that predate the comment. A first Step 6 run used `merged_patch` by mistake, and the Judge correctly failed numpy's "positive" on scope (it carried the PR's docstring and `import warnings`). That run was discarded and re-run with the head → merged delta.

| Step | Result | Tokens (in / out) | Output |
| --- | --- | --- | --- |
| 4 Intent | 3/3 valid structured intents, no retries | 5,556 / 1,513 | [`step4_intent.md`](results/step4_intent.md) |
| 5 Fix agent | 3/3 accepted, all checks pass, judge passed on attempt 1. Each diff matches the upstream fix in substance. | 32,666 / 5,113 | [`step5_fix.md`](results/step5_fix.md) |
| 6 Judge | 10/10 verdicts match expectation (6 positive, 4 negative) | 15,130 / 4,382 | [`step6_judge.md`](results/step6_judge.md) |

Raw JSON for each step sits next to its `.md`. About 69k input and 17k output tokens were spent in all, including the discarded Step 6 run and one credential smoke test.

### What a human needs to check

- **Step 4.** Do the three intents capture what the reviewer meant? All three read as on target to the agent. ansible's `must_introduce` is the whole expression `C.ANSIBLE_COW_WHITELIST and any(C.ANSIBLE_COW_WHITELIST)`, which is stricter than the comment's wording.
- **Step 5.** Are the diffs on target, and is any of them a shallow fix in the right place?
  - ansible is identical to upstream.
  - numpy reads "deprecated since NumPy 1.16", where upstream reads "v1.16".
  - python-telegram-bot moves the 3-D check into the row loop, as upstream does. It keeps `(str, bytes)` where upstream has `str`.
  - Two caveats. These are easy cases: the in-loop retry path fired only once, on numpy. Each run made only one exploratory tool call.
- **The one in-loop rejection was probably a false positive in crfix's checks.** On numpy, the first submission was rejected by `introduces:1.16`. `checks._word` treats `.` and word characters as boundaries, so `v1.16` does not match `1.16` (verified: `_word("1.16")` misses `"since NumPy v1.16,"`). `v1.16` is exactly what upstream merged. The model then rewrote it to `1.16` to satisfy the check. So the attempt count of 2 is evidence that the feedback path works mechanically, not that it improved the fix. The rejected plan's text was not recorded; only the rejection message was.
- **Step 6.** Is the Judge calibrated? Every positive passed, and every negative failed at least one verdict.
  - One caveat. The hand-written "shallow" negative for python-telegram-bot guards `keyboard[0][0]` but still only inspects the first row. The Judge passed it on request and root cause, and failed it only on `scope`, for the empty-keyboard guard the intent had listed as out of scope.
  - A human should decide whether that negative is really shallow relative to *this comment*. The comment asks only about indexing before the rows are validated, not about checking every row. If it is shallow, the Judge missed it, and the match came through scope alone.

## Reproducing

```bash
git clone --depth 1 https://github.com/c-CRAB-Benchmark/dataset.git /path/to/ccrab
.venv/bin/python validation/check_images.py /path/to/ccrab/results_pipeline_funnel/stage4_agent_resolved.jsonl \
    > validation/results/step1_image_manifest.jsonl
.venv/bin/python validation/select_subset.py /path/to/ccrab/results_pipeline_funnel/stage4_agent_resolved.jsonl \
    validation/results/step1_image_manifest.jsonl 10 > validation/results/step3_subset.json
.venv/bin/python validation/ground_subset.py /path/to/ccrab/results_pipeline_funnel/stage4_agent_resolved.jsonl \
    validation/results/step3_subset.json /path/outside/repo/checkouts > validation/results/step4prep_grounding.jsonl
```

Steps 4–6 (calls the live model; needs `ANTHROPIC_API_KEY`):

```bash
for spec in "ansible ansible/ansible fbe854460ed2d86dc2b677e28e2970a1f1df4b33 167b9142b6033418ac46be85be82e1552a2af4d1" \
            "numpy numpy/numpy 1c2abd36473d9c178557f4cc2ce50094c9b4636b 263369c559bf8e7f78390eacb07aafab2cec4a4a" \
            "ptb python-telegram-bot/python-telegram-bot d5c0a5c041cf9a9d550a00eb263b77706348d244 61671a68c3e08b465e4a2b42f2333604457d0e95"; do
  set -- $spec; mkdir -p /path/to/repos/$1 && cd /path/to/repos/$1 && git init -q
  git fetch -q --depth 1 https://github.com/$2.git $3 && git checkout -q FETCH_HEAD
  git fetch -q --depth 1 https://github.com/$2.git $4; cd -
done
for step in step4 step5 step6; do
  .venv/bin/python validation/run_stages.py $step /path/to/ccrab/results_pipeline_funnel/stage4_agent_resolved.jsonl /path/to/repos
done
```

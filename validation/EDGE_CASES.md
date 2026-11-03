# Edge-case report

Edge cases in `crfix` found during the API-free part of the validation pass, together with what was done about each. Everything here was found and checked **without calling a model**. The live-model stages (Intent, Fix agent, Judge) are still unexercised; see `NEXT_STEPS.md`.

How each case was found:
- **real**: running the code on the 10 real c-CRAB repositories (`ground_subset.py`) or on the real GitHub API.
- **review**: a code review, then confirmed by a script or a failing test before it was fixed.
- **probe**: a deliberate offline experiment.

Every "fixed" row has a regression test. How those tests behave on the pre-fix code (`crfix/` reverted, tests kept):
- All 17 new behavioural tests in `test_checks`, `test_cli`, `test_evaluate` and `test_pipeline` **fail**.
- `test_history` and `test_repomap` do not import at all, because they use functions that did not exist before (`later_commits`, `statement_span`, `EXTERNAL`).
- Three guard tests pass on both versions. They pin behaviour that must not change: an exact dotted-name match, a first-attempt failure still raising, and unknown errors still raising.

R7 was first fixed only in `read_lines`. Its test caught the strict UTF-8 reads that remained in `JediIndex`, and those were fixed before this report was written.

## Repo map (Jedi) on real code

| # | Case | Found | Effect before | Status |
| --- | --- | --- | --- | --- |
| R1 | Jedi raises internally (`AttributeError: 'NoneType' object has no attribute 'type'`) on some names. Seen on sympy `test_pycode.py:79`, in `goto` and again in `get_signatures().to_string()`. | real | The whole repo map for that comment crashed. | **Fixed.** Each Jedi call is guarded, so one bad name costs one symbol. `test_jedi_internal_error_costs_one_symbol` |
| R2 | The comment sits on a continuation line of a multi-line call (networkx `test_gml.py:558`, the string argument of `assert_parse_error(`). | real | 0 symbols: Jedi only reports names on the lines they appear on. | **Fixed.** The range widens to the smallest enclosing statement (`statement_span`); for a compound statement only the header is used. `test_statement_span_*`, `test_multiline_call_symbols_are_found` |
| R3 | Builtins and stdlib symbols (`isinstance`, `warnings.warn`, `typing.Sequence`) resolved to absolute host paths such as `/home/.../site-packages/jedi/third_party/typeshed/...`. | real | Host paths reached prompts. Empty-snippet "definitions" used up location slots. Name-only matches produced false references (numpy-12123 had 10 references, all to unrelated in-repo `warn`s). | **Fixed.** Symbols outside the repo are labelled `<external>` and not expanded. `test_external_symbols_do_not_leak_host_paths` |
| R4 | `src/` and `lib/` layouts (ansible keeps `lib/ansible`). | real | Names read `lib.ansible.utils...` and `import ansible` did not resolve into the repo. | **Fixed.** Those directories are added to Jedi's `sys.path` when they contain a package. `test_src_and_lib_layouts` |
| R5 | The comment sits on a docstring or string line (torchvision-4457). | real | 0 symbols. | **Expected.** There is no code on the line. Noted in README troubleshooting. |
| R6 | Attributes set dynamically (`C.ANSIBLE_COW_WHITELIST`, from ansible's generated constants). | real | Jedi resolves it as a local name. | **Open.** This is a static-analysis limit. SCIP would not do better. |
| R7 | A non-UTF-8 byte in the commented file. | probe | `UnicodeDecodeError` from `read_lines` crashed grounding. | **Fixed.** The file is read with `errors="replace"`. |
| R8 | The commented file does not exist at the given path. | review | Raw `FileNotFoundError` traceback. | **Fixed (UX).** The CLI prints `crfix: file not found: …` and exits 1. `test_missing_file_is_a_message_not_a_traceback` |
| R9 | Jedi returns several `goto` targets, and possibly references and search hits, in an order that changes between runs (numpy-12123: two `stacklevel` targets swapped in 1 of 3 runs). | real (reproducibility re-run, `ideas-free.md` C) | The same input gave a different prompt, and the `MAX_LOCATIONS` cut could keep different locations, which undermines the like-for-like 2×2 comparison. | **Fixed.** Results are sorted by location before use. `test_jedi_result_order_is_deterministic`; 3 fresh subset runs gave identical output |

Grounding results for all 10 instances are in `results/step4prep_grounding.jsonl`. Nine of the ten produce symbols; the exception is the docstring case R5. All 10 comment anchors were placed exactly: c-CRAB's `original_line` matched the diff hunk's last line at the reviewed commit in every case.

## Deterministic checks

| # | Case | Found | Effect before | Status |
| --- | --- | --- | --- | --- |
| C1 | Qualified names: `fields.JSONField` did not count as introducing `JSONField`, and `fields.CharField` did not count as still containing `CharField`. | review | The **correct** shop fix failed `introduces:`/`removes:` and was sent back to the model as wrong. `check_no_change` erred in both directions. | **Fixed.** A bare name may be qualified; a dotted name must match exactly. `test_qualified_names_*`, `test_no_change_sees_qualified_names`, `test_dotted_identifier_still_matches_exactly` |
| C2 | A non-UTF-8 file, a directory, or a missing file used as an edit target. | review | `UnicodeDecodeError` / `IsADirectoryError` escaped the tool loop. That breaks the CLAUDE.md rule that a failing check is a tool error, not an exception. | **Fixed.** These become `EditError`, and anything `validate` raises is fed back as a tool error. `test_unreadable_files_are_tool_errors_not_crashes`, `test_validate_exception_goes_back_to_the_model` |
| C3 | The same file spelled differently (`./a.py`, `a//a.py`, `a.py`). | review | Tracked as separate in-memory files, so `apply()` lost an edit, and the locality check failed for `./`. | **Fixed.** Paths are normalised. `test_path_spellings_are_one_file` |
| C4 | CRLF files. | review | `apply()` rewrote every line ending, producing a whole-file diff. | **Fixed.** Newlines are normalised for matching and restored on write. `test_crlf_files_keep_their_line_endings` |

## Pipeline and tool loop

| # | Case | Found | Effect before | Status |
| --- | --- | --- | --- | --- |
| P1 | The judge says `scope_ok=False` on every attempt. | review | `Resolution.accepted` ignored scope, so `--apply` wrote the fix and exited 0. | **Fixed.** `test_scope_rejection_is_not_accepted` |
| P2 | Two `submit_fix_plan` calls in one turn: a good one, then a bad one. | review | The returned plan and the recorded diff and checks came from different submissions, and the judge saw the wrong diff. | **Fixed.** The loop returns at the first accepted submission. `test_two_submissions_in_one_turn_keep_diff_and_plan_together` |
| P3 | The judge rejects attempt 1, then attempt 2 hits `LLMError` (30 turns or 3 nudges). | review | The whole resolve raised, and the checks-passing attempt 1 was lost. | **Fixed.** Attempt 1 is kept and reported. `test_failed_retry_keeps_the_earlier_attempt`. A failure on attempt 1 still raises: `test_first_attempt_failure_still_raises`. |
| P4 | No API key. | probe | Grounding ran, then a raw `TypeError: Could not resolve authentication method` traceback. | **Fixed (UX).** A one-line explanation, exit 1. `test_resolve_errors_are_explained` |

## Scorer (`evaluate.py`)

| # | Case | Found | Effect before | Status |
| --- | --- | --- | --- | --- |
| E1 | The natural correct trigsimp fix has to edit `from physics.cas import Float, cos, simplify, sin`, a line that also names `Float`. | review | It was scored as intent drift ("touched unrequested `Float`"). The old test's "OK" diff left `trigsimp` unimported. | **Fixed.** `forbid_changed` compares counts, not presence. `test_import_rewrite_is_not_touching_float` |
| E2 | Removed lines whose text starts with `--` or `++` (SQL comments, Markdown rules). | review | Mistaken for `---`/`+++` file headers and dropped. | **Fixed.** Hunks are read by the line counts in their `@@` headers. `test_dash_dash_content_lines_are_not_headers` |
| E3 | `preferred` on an unresolved run. | review | Counted, which inflated the summary. | **Fixed.** `test_preferred_requires_resolved` |
| E4 | An unexpected exception in one eval case. | review | Aborted the whole ablation run, because only `LLMError` was caught. | **Fixed.** The case is recorded as an error row and the run continues. |

## History

| # | Case | Found | Effect before | Status |
| --- | --- | --- | --- | --- |
| H1 | `crfix harvest` run twice into the same file. | review | Every thread was doubled, which skewed BM25 document frequencies and filled the top-k with duplicates. | **Fixed.** Dedupe on (pr, file, comment). `test_add_skips_duplicate_threads`, `test_harvest_twice_does_not_duplicate` |
| H2 | A PR rebased after review: every commit is dated after every comment. | review | The "resolution" was the first commit touching the file, often the commit that was reviewed rather than the fix. | **Fixed.** Pairing follows PR order after `original_commit_id`, and falls back to dates only when that commit was force-pushed away. `test_later_commits_follows_pr_order_not_dates` |
| H3 | A reply from a deleted GitHub account (`user: null`). | review | `TypeError` aborted the harvest. | **Fixed.** Shown as `ghost`. `test_harvester_end_to_end_offline` |
| H4 | The same commit probed for several threads. | review | One API call per thread per commit, which burns rate limit. | **Fixed.** Commit files are cached. Covered by the same test. |
| H5 | A live run against the real GitHub API. | real | Never run before. | **Ran** against `HenryASU/code-review-agent`, the only repository this session's token reaches. Auth, pagination and the merged filter all worked; PR #1 has no review comments, so 0 threads. A run on a repo with real review traffic is still open. |
| H6 | A history JSONL with one truncated or invalid line (hand-edited, or a harvest killed mid-write). | probe (overwatch) | `HistoryStore.load` raised, so `context`, `resolve` and `eval` all failed on that repo. | **Fixed.** Bad lines are skipped with a warning naming them, and `save` writes atomically. `test_load_skips_malformed_lines`, `test_save_is_atomic` |

## Overwatch log

Each row above marked *probe (overwatch)* came from the recurring QA loop: one new probe per tick, with a test written before the fix.

## Not done, and why

- **SCIP on real `scip print --json` output.** Installing `@sourcegraph/scip-python` and the `scip` CLI was refused by this session's permission policy for external code. This needs a local run, or explicit permission, before the SCIP backend can be called verified.
- **Anything that calls a model** (Intent, Fix agent, Judge, `crfix eval`). The runbook gates these on the API-credential decision. Nothing here substitutes for them.
- **Docker image pulls** (runbook Step 1). Blocked by this environment's egress policy; see `validation/README.md`.

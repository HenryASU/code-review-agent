# Where crfix and the standard fixer disagree (final config, 50 cases)

Seven of the 50 cases have different scores: the standard fixer is better on six, crfix on one. Four of the
six count on the paper's 234 validated tests. The other two differ only on tests that failed c-CRAB's
validation. Material: `validation/results/trackb/claude-sonnet-4-6-final/<case>/result.json` (crfix diff,
per-test output, logs), the published stock diff, and the hidden test code in c-CRAB's `testgen_combined`.

## Standard fixer better, validated tests (4)

| Case | Hidden test checks | What crfix did | Cause |
|---|---|---|---|
| sentry-71942 | 404 instead of 405 when the feature flag is off | Gave up after 20 turns on exactly that comment; 405 left in place | **Check bug.** `_word` did not match a name after a dot, so `status.HTTP_405_METHOD_NOT_ALLOWED` was never seen as removed, and every correct fix was rejected (11 times). Already fixed by the QA pass on `subscription-backend` (a bare name now matches when qualified). |
| airflow-32366 | `Dockerfile` change asked by the reviewer | Gave up after 20 turns on the `Dockerfile` comment | Fix loop stuck on a non-Python file |
| ansible-65021 | No leftover `debug:` tasks in a YAML test playbook | Fixed some of the four overlapping "debug task" comments, gave up on one; two `debug:` tasks remain | Fix loop stuck on a non-Python file; overlapping comments on the same lines |
| sqlfluff-865 | Generated parse fixture `update.yml` has no nested `table_reference` | Made the same code fix as the standard fixer (`type = "aliased_table_reference"`) but did not regenerate the YAML fixture; gave up on both fixture comments | The test checks a generated artifact, and crfix got stuck on the fixture comments |

All four losses involve a fix loop that hit its cap. One of them, sentry, was caused by a check bug that is
already fixed. Across all 369 comments, crfix gave up on 12% of comments on Python files (40/328) and 17% on
other files (7/41).

## Standard fixer better, unvalidated tests only (2)

| Case | Hidden test checks | What crfix did |
|---|---|---|
| dvc-2596 | Both early-return guards removed from a bash completion script | Removed the guard in the branch the review pointed at, but not the identical guard ten lines below (partial fix) |
| netbox-7662 | Literal `blank=False` in `ASNField(...)` | Removed `blank=True, null=True`. The field is required either way, since `blank=False` is Django's default, but the test wants the literal text |

## crfix better (1)

**haystack-1604.** The human reviewer asked that `delete_labels` match the signature of `delete_documents`.
Claude Code's review never said that directly. It only noted that callers must branch on the store type. crfix's
Interpret step turned this into "add a first-class `ids` parameter to `delete_labels`, mirroring
`delete_documents`". The fix loop then looked up `delete_documents` with `find_definition` and copied its
signature into every store. Both validated tests passed. The standard fixer passed neither.

## Takeaways for the final report

1. Every validated loss traces to a capped fix loop, not to a wrong fix that crfix accepted. One cause, the
   dotted-name check bug, is fixed. Non-Python files (YAML, Dockerfile, generated fixtures) are the main
   remaining weak spot: there is no repo map for them, and they carry more overlapping comments.
2. Two of the six losses are on tests that check exact text (`blank=False`, a regenerated fixture) rather
   than behaviour.
3. The single win is the clearest example of the design working as intended: Interpret recovers the
   reviewer's underlying request, and the repo map supplies the project's existing pattern.

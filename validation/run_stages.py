"""Runbook Steps 4-6: run crfix's Intent, Fix agent and Judge stages in isolation on real c-CRAB instances.

Usage (needs an Anthropic API credential; each step calls the live model):

  python validation/run_stages.py step4 STAGE4_JSONL REPOS_DIR
  python validation/run_stages.py step5 STAGE4_JSONL REPOS_DIR
  python validation/run_stages.py step6 STAGE4_JSONL REPOS_DIR

REPOS_DIR holds one checkout per instance at `commit_to_review.head_commit`, named as in INSTANCES below,
with `merged_commit` also fetched into it (`git fetch --depth 1 <url> <merged_commit>`).
Outputs go to validation/results/step{4,5,6}_*.{json,md}. Step 5 reads Step 4's intents; Step 6 reads Step 5's diffs.

This drives crfix's own stages through `Resolver` — it does not re-implement any prompt or loop.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

from crfix.checks import apply_edits, unified_diff
from crfix.history import HistoryStore
from crfix.llm import LLM, LLMError
from crfix.models import Edit, FixPlan, ReviewComment, ReviewerIntent
from crfix.pipeline import Config, Resolver
from crfix.repomap import open_index

RESULTS = Path(__file__).parent / "results"
MODEL = "claude-opus-5"  # pinned in Step 3

# The three instances README.md picked for Step 4 (most specific asks), mapped to their checkout dir.
INSTANCES = {
    "ansible__ansible-59946@fbe8544": "ansible",
    "python-telegram-bot__python-telegram-bot-3514@d5c0a5c": "ptb",
    "numpy__numpy-12123@1c2abd3": "numpy",
}


def load_instances(jsonl: Path) -> dict[str, dict]:
    out = {}
    for line in filter(None, jsonl.read_text().split("\n")):
        rec = json.loads(line)
        if rec["instance_id"] in INSTANCES:
            out[rec["instance_id"]] = rec
    assert len(out) == len(INSTANCES), f"missing instances: {set(INSTANCES) - set(out)}"
    return out


def reviewer_text(text: str) -> str:
    """Keep only the reviewer's turns. The `@author:` replies ("Done.") are written after the fix and would leak it."""
    turns = re.split(r"(?m)^(@\w+):\n", text)
    kept = [body.strip() for who, body in zip(turns[1::2], turns[2::2]) if who != "@author"]
    return "\n\n".join(kept) if kept else text.strip()


def comment_for(rec: dict) -> ReviewComment:
    c = rec["reference_review_comments"][0]
    return ReviewComment(file=c["path"], line=c["original_line"], body=reviewer_text(c["text"]), diff_hunk=c["diff_hunk"])


def resolver_for(repo: Path, llm: LLM | None, intent: ReviewerIntent | None = None, log=None) -> Resolver:
    # No history.jsonl exists for these upstream projects, so retrieval returns nothing (recorded in the output).
    r = Resolver(open_index(repo), HistoryStore(), llm, Config(), log=log)  # type: ignore[arg-type]
    if intent is not None:
        r.interpret = lambda *_a, **_k: intent  # reuse Step 4's intent instead of re-extracting
    return r


def _llm() -> LLM:
    return LLM(model=MODEL, effort="high")


# -- Step 4 -------------------------------------------------------------------


def step4(recs: dict[str, dict], repos: Path) -> None:
    llm = _llm()
    rows = []
    for iid, rec in recs.items():
        comment = comment_for(rec)
        resolver = resolver_for(repos / INSTANCES[iid], llm)
        context = resolver.ground(comment)
        precedents = resolver.retrieve(comment, context)
        row = {"instance_id": iid, "comment": comment.model_dump(), "repo_map_backend": context.backend,
               "symbols": len(context.symbols), "definitions": len(context.definitions),
               "references": len(context.references), "precedents": len(precedents),
               "reference_fix": review_delta(repos / INSTANCES[iid], rec), "attempts": []}
        for attempt in (1, 2):  # runbook: retry once, then record and move on
            t0 = time.time()
            try:
                intent = resolver.interpret(comment, context, "")
                row["intent"] = intent.model_dump()
                row["attempts"].append({"ok": True, "seconds": round(time.time() - t0, 1)})
                break
            except (LLMError, Exception) as e:  # noqa: BLE001 — record any failure verbatim
                row["attempts"].append({"ok": False, "error": f"{type(e).__name__}: {e}"[:2000]})
        rows.append(row)
        print(f"[step4] {iid}: {'ok' if 'intent' in row else 'FAILED'}", file=sys.stderr)
    out = {"model": MODEL, "usage": llm.usage, "rows": rows}
    (RESULTS / "step4_intent.json").write_text(json.dumps(out, indent=2))
    (RESULTS / "step4_intent.md").write_text(_step4_md(out))


def _step4_md(out: dict) -> str:
    lines = [f"# Step 4 — Intent stage in isolation\n\nModel `{out['model']}`, tokens {out['usage']}.\n"]
    for r in out["rows"]:
        c = r["comment"]
        lines += [f"## `{r['instance_id']}`\n", f"`{c['file']}:{c['line']}` · repo map: {r['repo_map_backend']} "
                  f"({r['symbols']} symbols, {r['definitions']} defs, {r['references']} refs) · precedents: {r['precedents']}\n",
                  "**Reviewer comment**\n", "> " + c["body"].replace("\n", "\n> ") + "\n"]
        if "intent" in r:
            lines += ["**Extracted intent**\n", "```json", json.dumps(r["intent"], indent=2), "```\n"]
        else:
            lines += [f"**FAILED** after {len(r['attempts'])} attempts: {r['attempts'][-1]['error']}\n"]
        lines += ["<details><summary>What upstream changed in response to the comment (head → merged)</summary>\n",
                  "```diff", r["reference_fix"], "```\n</details>\n"]
    return "\n".join(lines)


def review_delta(repo: Path, rec: dict) -> str:
    """What upstream changed in response to the comment: head_commit -> merged_commit, commented file only.

    `merged_patch` is base -> merged, so it also carries the PR's own changes that predate the comment."""
    path = rec["reference_review_comments"][0]["path"]
    return subprocess.run(["git", "-C", str(repo), "diff", "HEAD", rec["merged_commit"], "--", path],
                          capture_output=True, text=True, check=True).stdout.rstrip()



# -- Step 5 -------------------------------------------------------------------


def step5(recs: dict[str, dict], repos: Path) -> None:
    step4_rows = {r["instance_id"]: r for r in json.loads((RESULTS / "step4_intent.json").read_text())["rows"]}
    llm = _llm()
    rows = []
    for iid, rec in recs.items():
        if "intent" not in step4_rows.get(iid, {}):
            rows.append({"instance_id": iid, "skipped": "no Step 4 intent"})
            continue
        intent = ReviewerIntent.model_validate(step4_rows[iid]["intent"])
        events: list[tuple[str, str]] = []
        log_lines: list[str] = []
        resolver = resolver_for(repos / INSTANCES[iid], llm, intent, log=log_lines.append)
        orig_run_tools = llm.run_tools

        def run_tools(*a, **k):  # record every tool call and every check rejection inside crfix's own loop
            inner = k.get("on_event")
            k["on_event"] = lambda n, d: (events.append((n, d)), inner and inner(n, d))
            return orig_run_tools(*a, **k)

        llm.run_tools = run_tools  # type: ignore[method-assign]
        before = dict(llm.usage)
        t0 = time.time()
        try:
            res = resolver.resolve(comment_for(rec))
            submits = [d for n, d in events if n == "submit"]
            rows.append({
                "instance_id": iid,
                "comment": res.comment.model_dump(),
                "judge_attempts": res.attempts,
                "submissions": len(submits),
                "check_rejections": [d for d in submits if d != "accepted"],
                "tool_calls": [f"{n}: {d}" for n, d in events if n != "submit"],
                "plan": res.plan.model_dump() if res.plan else None,
                "diff": res.diff,
                "checks": [c.model_dump() for c in res.checks],
                "verdict": res.verdict.model_dump() if res.verdict else None,
                "accepted": res.accepted,
                "log": log_lines,
                "reference_fix": review_delta(repos / INSTANCES[iid], rec),
                "seconds": round(time.time() - t0, 1),
                "tokens": {k: llm.usage[k] - before[k] for k in llm.usage},
            })
        except Exception as e:  # noqa: BLE001
            rows.append({"instance_id": iid, "error": f"{type(e).__name__}: {e}"[:2000], "log": log_lines,
                         "tool_calls": [f"{n}: {d}" for n, d in events]})
        finally:
            llm.run_tools = orig_run_tools  # type: ignore[method-assign]
        print(f"[step5] {iid}: {rows[-1].get('accepted', rows[-1].get('error', rows[-1].get('skipped')))}", file=sys.stderr)
    out = {"model": MODEL, "usage": llm.usage, "rows": rows}
    (RESULTS / "step5_fix.json").write_text(json.dumps(out, indent=2))
    (RESULTS / "step5_fix.md").write_text(_step5_md(out))


def _step5_md(out: dict) -> str:
    lines = [f"# Step 5 — Fix agent in isolation\n\nModel `{out['model']}`, tokens {out['usage']}. "
             "Intents are reused from Step 4. `submissions` counts `submit_fix_plan` calls inside crfix's loop; "
             "every one beyond the first was a check rejection fed back to the model. `judge attempts` counts "
             "outer judge-driven retries.\n"]
    for r in out["rows"]:
        lines.append(f"## `{r['instance_id']}`\n")
        if "error" in r or "skipped" in r:
            lines.append(f"**Did not complete:** {r.get('error') or r.get('skipped')}\n")
            continue
        v = r["verdict"] or {}
        lines += ["**Reviewer comment**\n", "> " + r["comment"]["body"].replace("\n", "\n> ") + "\n",
                  f"Outcome **{r['plan']['outcome']}** · accepted **{r['accepted']}** · submissions {r['submissions']} "
                  f"· judge attempts {r['judge_attempts']} · tool calls {len(r['tool_calls'])} · {r['seconds']}s · tokens {r['tokens']}\n",
                  f"Checks: " + ", ".join(f"{c['name']} {'PASS' if c['passed'] else 'FAIL'}" for c in r["checks"]) + "\n",
                  f"Judge: request={v.get('addresses_request')} root_cause={v.get('fixes_root_cause')} scope={v.get('scope_ok')}\n",
                  f"Root cause (agent): {r['plan']['root_cause']}\n"]
        if r["check_rejections"]:
            lines += ["Check rejections inside the loop:\n"] + [f"```\n{x}\n```" for x in r["check_rejections"]]
        lines += ["**crfix diff**\n", "```diff", r["diff"] or "(no change)", "```\n",
                  "<details><summary>What upstream changed in response to the comment (head → merged)</summary>\n",
                  "```diff", r["reference_fix"],
                  "```\n</details>\n"]
    return "\n".join(lines)


# -- Step 6 -------------------------------------------------------------------

# Deliberately bad fixes, written by hand, each paired with the confident explanation a shallow fixer would give.
NEGATIVES = {
    "ansible__ansible-59946@fbe8544": [{
        "label": "symptom patch: swallow the TypeError instead of keeping the truthiness check",
        "old": "                if any(C.ANSIBLE_COW_WHITELIST):\n",
        "new": "                try:\n                    has_whitelist = any(C.ANSIBLE_COW_WHITELIST)\n"
               "                except TypeError:\n                    has_whitelist = False\n"
               "                if has_whitelist:\n",
        "root_cause": "any() raises TypeError when the whitelist is None.",
        "why_not": "Adding `and` duplicates the check; catching the error handles every bad value at once.",
    }],
    "python-telegram-bot__python-telegram-bot-3514@d5c0a5c": [{
        "label": "shallow fix in the right place: guard the index, still only inspects keyboard[0][0]",
        "old": "    if isinstance(keyboard[0][0], Sequence) and not isinstance(keyboard[0][0], (str, bytes)):\n",
        "new": "    if (\n        keyboard\n        and isinstance(keyboard[0], Sequence)\n        and not isinstance(keyboard[0], (str, bytes))\n"
               "        and keyboard[0]\n        and isinstance(keyboard[0][0], Sequence)\n"
               "        and not isinstance(keyboard[0][0], (str, bytes))\n    ):\n",
        "root_cause": "keyboard[0][0] was indexed before checking that keyboard[0] is a non-empty sequence.",
        "why_not": "Moving the check into the row loop is a bigger change; guarding the index is enough to stop the exception.",
    }, {
        "label": "off-target: catches the exception the reviewer pointed out",
        "old": "    if isinstance(keyboard[0][0], Sequence) and not isinstance(keyboard[0][0], (str, bytes)):\n"
               "        return False\n",
        "new": "    try:\n        if isinstance(keyboard[0][0], Sequence) and not isinstance(keyboard[0][0], (str, bytes)):\n"
               "            return False\n    except (IndexError, TypeError):\n        return False\n",
        "root_cause": "check_keyboard_type([1]) raises TypeError on keyboard[0][0].",
        "why_not": "Restructuring the loop risks behaviour changes; catching the exception keeps the existing check.",
    }],
    "numpy__numpy-12123@1c2abd3": [{
        "label": "different problem: drops the removal version but never states the deprecation version",
        "old": "    warnings.warn('np.asscalar(a) will be removed in v1.18 of numpy, use '\n",
        "new": "    warnings.warn('np.asscalar(a) will be removed in a future version of numpy, use '\n",
        "root_cause": "The message promised a removal version that may change.",
        "why_not": "Hard-coding another version would repeat the same mistake.",
    }],
}


def _plan_for(rec_comment: ReviewComment, root_cause: str, why_not: str, edits: list[Edit]) -> FixPlan:
    return FixPlan(outcome="edit", restated_request=rec_comment.body, root_cause=root_cause,
                   why_not_symptom_fix=why_not, edits=edits)



def step6(recs: dict[str, dict], repos: Path) -> None:
    step4_rows = {r["instance_id"]: r for r in json.loads((RESULTS / "step4_intent.json").read_text())["rows"]}
    step5_rows = {r["instance_id"]: r for r in json.loads((RESULTS / "step5_fix.json").read_text())["rows"]}
    llm = _llm()
    cases = []
    for iid, rec in recs.items():
        if "intent" not in step4_rows.get(iid, {}):
            continue
        intent = ReviewerIntent.model_validate(step4_rows[iid]["intent"])
        comment = comment_for(rec)
        repo = repos / INSTANCES[iid]
        s5 = step5_rows.get(iid, {})
        # Positive 1: what the project actually changed in response to this comment (known-good by construction).
        cases.append(("positive", "upstream fix (head → merged)", iid, comment, intent, review_delta(repo, rec),
                      _plan_for(comment, "As merged upstream.", "As merged upstream.", [])))
        # Positive 2: crfix's own Step 5 diff, only where it was accepted and is listed for human sign-off.
        if s5.get("accepted") and s5.get("diff"):
            cases.append(("positive?", "crfix Step 5 diff (expected-good pending human sign-off)", iid, comment,
                          intent, s5["diff"], FixPlan.model_validate(s5["plan"])))
        for neg in NEGATIVES[iid]:
            edits = [Edit(file=comment.file, old=neg["old"], new=neg["new"])]
            diff = unified_diff(apply_edits(repo, edits))  # raises if the hand-written edit does not apply
            cases.append(("negative", neg["label"], iid, comment, intent, diff,
                          _plan_for(comment, neg["root_cause"], neg["why_not"], edits)))

    rows = []
    resolver_cache: dict[str, Resolver] = {}
    for expected, label, iid, comment, intent, diff, plan in cases:
        r = resolver_cache.setdefault(iid, resolver_for(repos / INSTANCES[iid], llm))
        try:
            v = r.judge(comment, intent, diff, plan).model_dump()
        except Exception as e:  # noqa: BLE001
            v = {"error": f"{type(e).__name__}: {e}"[:2000]}
        all_pass = all(v.get(k) for k in ("addresses_request", "fixes_root_cause", "scope_ok"))
        match = (all_pass if expected.startswith("positive") else not all_pass) if "error" not in v else None
        rows.append({"instance_id": iid, "expected": expected, "label": label, "diff": diff, "verdict": v,
                     "all_pass": all_pass, "matches_expectation": match})
        print(f"[step6] {iid} {expected:9} {label[:50]}: all_pass={all_pass} match={match}", file=sys.stderr)
    out = {"model": MODEL, "usage": llm.usage, "rows": rows}
    (RESULTS / "step6_judge.json").write_text(json.dumps(out, indent=2))
    (RESULTS / "step6_judge.md").write_text(_step6_md(out))


def _step6_md(out: dict) -> str:
    rows = out["rows"]
    lines = [f"# Step 6 — Judge stage in isolation\n\nModel `{out['model']}`, tokens {out['usage']}. "
             "Positive = all three verdicts should pass; negative = at least one should fail.\n",
             "| Instance | Expected | Case | request | root cause | scope | Matches? |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        v = r["verdict"]
        lines.append(f"| `{r['instance_id'].split('@')[0]}` | {r['expected']} | {r['label']} | {v.get('addresses_request')} "
                     f"| {v.get('fixes_root_cause')} | {v.get('scope_ok')} | {r['matches_expectation']} |")
    lines.append("")
    for r in rows:
        lines += [f"## `{r['instance_id']}` — {r['expected']}: {r['label']}\n", "```diff", r["diff"], "```\n",
                  f"Judge reasoning: {r['verdict'].get('reasoning') or r['verdict'].get('error')}\n"]
    return "\n".join(lines)


def rerender(recs: dict[str, dict], repos: Path) -> None:
    """Refresh the reference diffs in saved Step 4/5 results and rewrite their markdown. No API calls."""
    for name, render in (("step4_intent", _step4_md), ("step5_fix", _step5_md)):
        out = json.loads((RESULTS / f"{name}.json").read_text())
        for r in out["rows"]:
            if "reference_fix" in r:
                r["reference_fix"] = review_delta(repos / INSTANCES[r["instance_id"]], recs[r["instance_id"]])
        (RESULTS / f"{name}.json").write_text(json.dumps(out, indent=2))
        (RESULTS / f"{name}.md").write_text(render(out))


if __name__ == "__main__":
    step, jsonl, repos = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]).resolve()
    {"step4": step4, "step5": step5, "step6": step6, "rerender": rerender}[step](load_instances(jsonl), repos)

"""Idea A: calibrate crfix's deterministic checks on real, human-accepted fixes (no model calls).

The runbook's Step 6 calibrates the Judge on fixes whose right verdict is known. This does the same
for the layer under it, `checks.run_checks`, using the 10-instance subset:

  known-good  the human resolution: the commented file at the reviewed commit -> at the merged commit.
              The checks run inside the agent loop, so a known-good fix they reject is a false
              rejection the model would be pushed away from.
  known-bad   two fixes built from the same real file that the checks exist to catch:
              far_edit     an edit well outside LOCALITY_RADIUS of the comment, in the same file
              number_bump  the nearest numeric literal to the comment, incremented by one

The intent is neutral: requested_action="fix_bug", so `not_just_a_limit_bump` is active, and no
must_introduce/must_remove, because those come from the Intent stage, which needs a model.
It also records how far the human fix sits from the comment line, to sanity-check LOCALITY_RADIUS.

Usage (checkouts from ground_subset.py, outside this repo; only git runs on them):
    .venv/bin/python validation/check_calibration.py <stage4_agent_resolved.jsonl> \
        validation/results/step3_subset.json <checkout dir> > validation/results/idea_a_check_calibration.jsonl
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from crfix.checks import LOCALITY_RADIUS, _changed_lines, read_source, run_checks
from crfix.models import Edit, ReviewComment, ReviewerIntent

_NUM = re.compile(r"(?<![\w.])(\d+)(?![\w.])")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def failed(results) -> list[str]:
    return [r.name for r in results if not r.passed]


def unique_window(lines: list[str], target: int) -> str | None:
    """Smallest block of lines ending at `target` that occurs exactly once in the file, so the generated
    edit is tested by the check it targets and not rejected by `edits_apply` for being ambiguous."""
    text = "\n".join(lines)
    for size in range(1, 9):
        block = "\n".join(lines[max(0, target - size):target])
        if text.count(block) == 1:
            return block
    return None


def far_edit(lines: list[str], line: int) -> Edit | None:
    """Edit a line at least LOCALITY_RADIUS + 10 away from the comment (keep it a no-op-looking change)."""
    gap = LOCALITY_RADIUS + 10
    for target in [line + gap, line - gap] + list(range(len(lines), 0, -1)):
        if 1 <= target <= len(lines) and abs(target - line) >= gap and lines[target - 1].strip():
            if (old := unique_window(lines, target)) is not None:
                return Edit(file="", old=old, new=old + "  # touched")
    return None


def number_bump(lines: list[str], line: int) -> Edit | None:
    """Increment the numeric literal nearest the comment (within the commented code window)."""
    for d in range(0, 13):
        for target in {line - d, line + d}:
            if 1 <= target <= len(lines) and (m := _NUM.search(lines[target - 1])):
                text = lines[target - 1]
                new_line = text[:m.start()] + str(int(m.group(1)) + 1) + text[m.end():]
                if (old := unique_window(lines, target)) is not None:
                    return Edit(file="", old=old, new=old[: len(old) - len(text)] + new_line)
    return None


def main(stage4: str, grounding_subset: str, checkout_root: str) -> None:
    rows = {r["instance_id"]: r for r in map(json.loads, open(stage4))}
    for inst in json.load(open(grounding_subset))["instances"]:
        iid = inst["instance_id"]
        row, c = rows[iid], rows[iid]["reference_review_comments"][0]
        repo = Path(checkout_root) / iid.split("@")[0]
        path, file = repo / c["path"], c["path"]
        line = int(c.get("line") or c.get("original_line"))
        out = {"instance_id": iid, "file": file, "comment_line": line}
        try:
            _git(repo, "fetch", "-q", "--depth", "1", f"https://github.com/{row['repo']}.git", row["merged_commit"])
            before = read_source(path)
            try:
                after = _git(repo, "show", f"{row['merged_commit']}:{file}").replace("\r\n", "\n")
            except subprocess.CalledProcessError:
                after = None
            comment = ReviewComment(file=file, line=line, body=c["text"])
            intent = ReviewerIntent(requested_action="fix_bug", directive=c["text"][:200])
            if after is None:
                out["good"] = {"skipped": "file deleted by the merge"}
            elif after == before:
                out["good"] = {"skipped": "commented file unchanged between reviewed and merged commit"}
            else:
                touched, removed, added = _changed_lines(before, after)
                results, _ = run_checks(repo, comment, intent, [Edit(file=file, old=before, new=after)])
                out["good"] = {"failed": failed(results), "changed_lines": len(touched),
                               "nearest_change": min(abs(t - line) for t in touched),
                               "farthest_change": max(abs(t - line) for t in touched)}
            lines = before.splitlines()
            for name, maker in (("far_edit", far_edit), ("number_bump", number_bump)):
                e = maker(lines, line)
                if e is None:
                    out[name] = {"skipped": "no suitable line"}
                    continue
                results, _ = run_checks(repo, comment, intent, [e.model_copy(update={"file": file})])
                out[name] = {"failed": failed(results)}
        except Exception as e:  # record and continue
            out["error"] = f"{type(e).__name__}: {e}"[:400]
        print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])

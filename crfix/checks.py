"""Deterministic checks of a fix against the reviewer's intent.

These are cheap, explainable guards against the two target failure modes.
They run inside the agent loop (a failed check is sent back to the model)
and again in evaluation.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

from .models import CheckResult, Edit, ReviewComment, ReviewerIntent

LOCALITY_RADIUS = 40
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _word(identifier: str) -> re.Pattern:
    # Match `simplify` but not `trigsimplify`; allow dotted names like `models.TextField`.
    name = identifier.strip().rstrip("()")
    return re.compile(rf"(?<![\w.]){re.escape(name)}(?!\w)")


class EditError(ValueError):
    pass


def apply_edits(repo: Path, edits: list[Edit]) -> dict[str, tuple[str, str]]:
    """Apply edits in memory. Returns {file: (before, after)}; raises EditError if any edit is not unique."""
    files: dict[str, tuple[str, str]] = {}
    for e in edits:
        path = (repo / e.file).resolve()
        if not path.is_relative_to(repo.resolve()):
            raise EditError(f"{e.file}: path escapes repository")
        if e.file not in files:
            if not path.exists():
                raise EditError(f"{e.file}: file not found")
            text = path.read_text()
            files[e.file] = (text, text)
        before, current = files[e.file]
        count = current.count(e.old)
        if count != 1:
            where = "not found" if count == 0 else f"found {count} times"
            raise EditError(f"{e.file}: `old` text {where}; it must match exactly once (include surrounding lines)")
        files[e.file] = (before, current.replace(e.old, e.new, 1))
    return files


def unified_diff(files: dict[str, tuple[str, str]]) -> str:
    out = []
    for name, (before, after) in files.items():
        out.extend(
            difflib.unified_diff(
                before.splitlines(keepends=True), after.splitlines(keepends=True), f"a/{name}", f"b/{name}"
            )
        )
    return "".join(out)


def _changed_lines(before: str, after: str) -> tuple[list[int], str, str]:
    """1-indexed lines of `before` that changed, plus the removed and added text."""
    a, b = before.splitlines(), after.splitlines()
    touched, removed, added = [], [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        touched.extend(range(i1 + 1, max(i2, i1 + 1) + 1))
        removed.extend(a[i1:i2])
        added.extend(b[j1:j2])
    return touched, "\n".join(removed), "\n".join(added)


def run_checks(
    repo: Path,
    comment: ReviewComment,
    intent: ReviewerIntent,
    edits: list[Edit],
    related_files: set[str] | None = None,
) -> tuple[list[CheckResult], str]:
    results: list[CheckResult] = []
    try:
        files = apply_edits(repo, edits)
    except EditError as e:
        return [CheckResult(name="edits_apply", passed=False, detail=str(e))], ""
    results.append(CheckResult(name="edits_apply", passed=bool(edits), detail="" if edits else "no edits"))
    diff = unified_diff(files)

    removed_all, added_all, local = [], [], False
    end = comment.end_line or comment.line
    for name, (before, after) in files.items():
        touched, removed, added = _changed_lines(before, after)
        removed_all.append(removed)
        added_all.append(added)
        if name == comment.file and any(comment.line - LOCALITY_RADIUS <= t <= end + LOCALITY_RADIUS for t in touched):
            local = True
        elif related_files and name in related_files:
            local = True
    removed_text, added_text = "\n".join(removed_all), "\n".join(added_all)

    results.append(
        CheckResult(
            name="addresses_commented_code",
            passed=local,
            detail="" if local else f"no edit near {comment.file}:{comment.line} or in a file defining its symbols",
        )
    )

    for ident in intent.must_introduce:
        ok = bool(_word(ident).search(added_text))
        results.append(
            CheckResult(name=f"introduces:{ident}", passed=ok,
                        detail="" if ok else f"reviewer asked for `{ident}` but the fix does not add it")
        )
    for ident in intent.must_remove:
        pat = _word(ident)
        ok = len(pat.findall(removed_text)) > len(pat.findall(added_text))
        results.append(
            CheckResult(name=f"removes:{ident}", passed=ok,
                        detail="" if ok else f"reviewer asked to remove/replace `{ident}` but the fix keeps it")
        )

    if intent.requested_action in ("change_type", "fix_bug", "replace_api") and removed_text:
        only_numbers = _NUMBER.sub("N", removed_text) == _NUMBER.sub("N", added_text)
        results.append(
            CheckResult(
                name="not_just_a_limit_bump",
                passed=not only_numbers,
                detail="" if not only_numbers else
                "the fix only changes numeric constants — this treats the symptom, not the requested change",
            )
        )
    return results, diff

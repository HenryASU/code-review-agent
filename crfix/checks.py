"""Deterministic checks of a fix against the reviewer's intent.

These are cheap, explainable guards against the two target failure modes.
They run inside the agent loop (a failed check is sent back to the model)
and again in evaluation.
"""

from __future__ import annotations

import difflib
import posixpath
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .models import CheckResult, Edit, FixPlan, ReviewComment, ReviewerIntent

LOCALITY_RADIUS = 40
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
TEST_OUTPUT_TAIL = 3000
# Not copied into the scratch tree that tests run in: VCS metadata and caches only.
_TEST_COPY_IGNORE = shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".tox", "node_modules")


def _word(identifier: str) -> re.Pattern:
    # Match `simplify` but not `trigsimplify`. A bare name also matches when qualified (`JSONField` in
    # `fields.JSONField`); a dotted name (`models.TextField`) must match as written. A version-like number
    # (`1.16`) may follow a letter, as in `v1.16`, but not another digit.
    name = identifier.strip().rstrip("()")
    if name[:1].isdigit():
        before = r"(?<![\d.])"
    else:
        before = r"(?<![\w.])" if "." in name else r"(?<!\w)"
    return re.compile(rf"{before}{re.escape(name)}(?!\w)")


_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)+")
_QUOTES = str.maketrans({'"': "'", "`": "'"})


def _code_tokens(snippet: str) -> list[str]:
    """Names and version numbers inside a code snippet, e.g. `tables.A("x_y")` -> ["tables", "A", "x_y"]."""
    return _TOKEN.findall(snippet)


def _introduced(ident: str, added: str) -> bool:
    """Whether the added lines carry `ident`.

    Contracts sometimes quote whole expressions (`tables.A('changed_object')`). Requiring that exact text
    rejects correct fixes written slightly differently, so an expression also counts as introduced when
    every name in it appears in the added lines.
    """
    if _word(ident).search(added):
        return True
    norm = lambda t: re.sub(r"\s+", "", t.translate(_QUOTES))  # noqa: E731
    if norm(ident) and norm(ident) in norm(added):
        return True
    tokens = _code_tokens(ident)
    return len(tokens) > 1 and all(_word(t).search(added) for t in tokens)


def _removed(ident: str, removed: str, added: str) -> bool:
    pat = _word(ident)
    return len(pat.findall(removed)) > len(pat.findall(added))


class EditError(ValueError):
    pass


def norm_path(file: str) -> str:
    """Canonical repo-relative spelling, so `./a/b.py`, `a//b.py` and `a/b.py` are one file."""
    return posixpath.normpath(file.replace("\\", "/")).lstrip("/") if file else file


def read_source(path: Path) -> str:
    """Read a text file with newlines normalised to \\n. Raises EditError for anything that is not a
    readable UTF-8 file, so a bad path becomes a tool error for the model, never a crash."""
    if not path.is_file():
        raise EditError(f"{path.name}: not a regular file" if path.exists() else f"{path.name}: file not found")
    try:
        return path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError as e:
        raise EditError(f"{path.name}: not UTF-8 text ({e.reason} at byte {e.start})") from e
    except OSError as e:
        raise EditError(f"{path.name}: {e.strerror or e}") from e


def write_source(path: Path, text: str) -> None:
    """Write `text` (\\n newlines) back, keeping the file's CRLF line endings if it had them."""
    if path.exists() and b"\r\n" in path.read_bytes():
        text = text.replace("\n", "\r\n")
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def apply_edits(repo: Path, edits: list[Edit]) -> dict[str, tuple[str, str]]:
    """Apply edits in memory. Returns {file: (before, after)} keyed by normalised repo-relative path;
    raises EditError if a file cannot be read or any edit does not match exactly once."""
    root = repo.resolve()
    files: dict[str, tuple[str, str]] = {}
    for e in edits:
        path = (root / e.file).resolve()
        if not path.is_relative_to(root):
            raise EditError(f"{e.file}: path escapes repository")
        key = path.relative_to(root).as_posix()
        if key not in files:
            text = read_source(path)
            files[key] = (text, text)
        before, current = files[key]
        count = current.count(e.old)
        if count != 1:
            where = "not found" if count == 0 else f"found {count} times"
            raise EditError(f"{e.file}: `old` text {where}; it must match exactly once (include surrounding lines)")
        files[key] = (before, current.replace(e.old, e.new, 1))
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
    earlier: tuple[str, str] = ("", ""),
) -> tuple[list[CheckResult], str]:
    """`earlier` is (removed, added) text of fixes already applied in this run for other comments.

    Comments on the same lines often overlap: an earlier fix may already have made a change that a later
    comment's contract asks for. That change cannot be "added" or "removed" again, so it counts as done.
    """
    results: list[CheckResult] = []
    earlier_removed, earlier_added = earlier
    try:
        files = apply_edits(repo, edits)
    except EditError as e:
        return [CheckResult(name="edits_apply", passed=False, detail=str(e))], ""
    results.append(CheckResult(name="edits_apply", passed=bool(edits), detail="" if edits else "no edits; submit outcome 'no_change' if none are needed"))
    diff = unified_diff(files)

    removed_all, added_all, local = [], [], False
    end = comment.end_line or comment.line
    commented, related = norm_path(comment.file), {norm_path(f) for f in related_files or ()}
    for name, (before, after) in files.items():
        touched, removed, added = _changed_lines(before, after)
        removed_all.append(removed)
        added_all.append(added)
        if name == commented and any(comment.line - LOCALITY_RADIUS <= t <= end + LOCALITY_RADIUS for t in touched):
            local = True
        elif name in related:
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
        ok = _introduced(ident, added_text) or (
            _introduced(ident, earlier_added) and not _removed(ident, removed_text, added_text))
        results.append(
            CheckResult(name=f"introduces:{ident}", passed=ok,
                        detail="" if ok else f"reviewer asked for `{ident}` but the fix does not add it")
        )
    for ident in intent.must_remove:
        ok = _removed(ident, removed_text, added_text) or (
            _removed(ident, earlier_removed, earlier_added) and not _word(ident).search(added_text))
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


def check_no_change(repo: Path, comment: ReviewComment, intent: ReviewerIntent, plan: FixPlan) -> list[CheckResult]:
    """Guards for a plan that concludes the comment needs no code change.

    Declining to edit is only credible when it is explained, carries no stray edits, and does not
    contradict an explicit request: if the reviewer asked for `trigsimp` and the file has none, "no
    change" is the reviewer's request unmet, not a resolution.
    """
    reason = (plan.no_change_reason or "").strip()
    results = [
        CheckResult(name="no_change_explained", passed=bool(reason),
                    detail="" if reason else "outcome is no_change but no_change_reason is empty"),
        CheckResult(name="no_change_has_no_edits", passed=not plan.edits,
                    detail="" if not plan.edits else "outcome is no_change but edits were submitted; "
                    "use outcome 'edit' to change code"),
    ]
    path = (repo / comment.file).resolve()
    try:
        text = read_source(path) if path.is_relative_to(repo.resolve()) else ""
    except EditError:
        text = ""
    for ident in intent.must_introduce:
        ok = bool(_word(ident).search(text))
        results.append(CheckResult(
            name=f"no_change_but_missing:{ident}", passed=ok,
            detail="" if ok else f"reviewer asked for `{ident}`, which {comment.file} does not contain yet"))
    for ident in intent.must_remove:
        ok = not _word(ident).search(text)
        results.append(CheckResult(
            name=f"no_change_but_present:{ident}", passed=ok,
            detail="" if ok else f"reviewer asked to remove `{ident}`, which {comment.file} still contains"))
    return results


def run_tests(repo: Path, files: dict[str, tuple[str, str]], command: str, timeout: int) -> tuple[bool, str]:
    """Run `command` in a scratch copy of `repo` with `files` applied. Returns (passed, output tail).

    The repository itself is never modified.
    """
    with tempfile.TemporaryDirectory(prefix="crfix-tests-") as tmp:
        work = Path(tmp) / "repo"
        shutil.copytree(repo, work, symlinks=True, ignore=_TEST_COPY_IGNORE)
        for name, (_, after) in files.items():
            write_source(work / name, after)
        try:
            proc = subprocess.run(command, shell=True, cwd=work, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, f"timed out after {timeout}s"
        return proc.returncode == 0, (proc.stdout + proc.stderr)[-TEST_OUTPUT_TAIL:]


def regression_check(baseline_passed: bool, patched: tuple[bool, str], command: str) -> CheckResult:
    """Turn a test run into a check. Only a regression fails it.

    If the suite already fails before the fix, a failure afterwards says nothing about the fix, so the
    check passes and says the suite was red to begin with rather than blocking every submission.
    """
    passed, output = patched
    if passed:
        return CheckResult(name="tests_pass", passed=True)
    if not baseline_passed:
        return CheckResult(name="tests_pass", passed=True,
                           detail=f"`{command}` already fails without the fix; not enforced")
    return CheckResult(name="tests_pass", passed=False,
                       detail=f"`{command}` passes before the fix and fails after it:\n{output}")

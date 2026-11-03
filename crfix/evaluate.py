"""Evaluation: does the fix resolve what the reviewer meant?

Each case pins one failure mode. Scoring is deterministic over the produced diff:
  symptom_patch  — only numeric constants changed
  intent_drift   — the requested change is missing, or unrequested code was touched
  resolved       — neither, and the requested change is present
A case with `"no_change": true` expects an empty diff: any edit counts as intent drift.
Runs every case under several pipeline variants so the contribution of each
grounding source (repo map, history, intent stage, judge) can be measured.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .history import HistoryStore
from .llm import LLM
from .models import ReviewComment
from .pipeline import Config, Resolver
from .repomap import open_index

VARIANTS: dict[str, Config] = {
    "full": Config(),
    "no_history": Config(use_history=False),
    "no_repo_map": Config(use_repo_map=False),
    "baseline": Config(use_repo_map=False, use_history=False, use_intent=False, use_judge=False, max_attempts=1),
}

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


@dataclass
class Score:
    resolved: bool
    symptom_patch: bool
    intent_drift: bool
    preferred: bool
    notes: list[str] = field(default_factory=list)


def diff_lines(diff: str) -> tuple[list[str], list[str]]:
    """Added and removed lines of a unified diff.

    Hunk bodies are read by the line counts in their `@@` headers, so a removed line whose text starts
    with `--` (SQL comments, Markdown rules) is not mistaken for a `---` file header.
    """
    added, removed = [], []
    old_left = new_left = 0
    for line in diff.splitlines():
        if old_left <= 0 and new_left <= 0:
            if m := _HUNK.match(line):
                old_left, new_left = int(m.group(1) or 1), int(m.group(2) or 1)
            continue
        if line.startswith("\\"):  # "\ No newline at end of file"
            continue
        if line.startswith("-"):
            removed.append(line[1:])
            old_left -= 1
        elif line.startswith("+"):
            added.append(line[1:])
            new_left -= 1
        else:
            old_left -= 1
            new_left -= 1
    return added, removed


def _count(ident: str, text: str) -> int:
    return len(re.findall(rf"(?<![\w]){re.escape(ident)}(?!\w)", text))


def _has(ident: str, text: str) -> bool:
    return _count(ident, text) > 0


def score(expect: dict, diff: str) -> Score:
    added, removed = diff_lines(diff)
    a, r = "\n".join(added), "\n".join(removed)
    notes = []
    if expect.get("no_change"):
        if diff.strip():
            return Score(False, False, True, False, ["edited when no change was warranted"])
        return Score(True, False, False, False, ["no change, as expected"])
    if not diff.strip():
        return Score(False, False, True, False, ["empty diff"])

    symptom = bool(expect.get("forbid_numeric_only")) and _NUMBER.sub("N", a) == _NUMBER.sub("N", r)
    if symptom:
        notes.append("only numeric constants changed")

    drift = False
    wanted = expect.get("added_any") or []
    if wanted and not any(_has(w, a) for w in wanted):
        drift = True
        notes.append(f"none of {wanted} added")
    for ident in expect.get("removed_all") or []:
        if _count(ident, r) <= _count(ident, a):
            drift = True
            notes.append(f"`{ident}` not removed")
    for ident in expect.get("forbid_changed") or []:
        # Count, not presence: rewriting `from m import Float, simplify` to import trigsimp carries
        # `Float` through unchanged, and that is not touching it.
        if _count(ident, r) != _count(ident, a):
            drift = True
            notes.append(f"touched unrequested `{ident}`")

    resolved = not symptom and not drift
    preferred = resolved and bool(expect.get("preferred")) and _has(expect["preferred"], a)
    return Score(resolved, symptom, drift, preferred, notes)


def run_eval(cases_path: Path, variants: list[str], llm: LLM, log=print) -> list[dict]:
    cases = json.loads(cases_path.read_text())
    base = cases_path.parent
    rows = []
    for case in cases:
        for name in variants:
            config = VARIANTS[name]
            with tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "repo"
                shutil.copytree(base / case["repo"], repo, ignore=shutil.ignore_patterns("history.jsonl"))
                history = HistoryStore.load(base / case["history"]) if case.get("history") else None
                resolver = Resolver(open_index(repo), history, llm, config)
                row = {"case": case["id"], "failure_mode": case["failure_mode"], "variant": name}
                try:
                    res = resolver.resolve(ReviewComment(**case["comment"]))
                    s = score(case["expect"], res.diff)
                    row.update(resolved=s.resolved, symptom_patch=s.symptom_patch, intent_drift=s.intent_drift,
                               preferred=s.preferred, notes=s.notes, attempts=res.attempts, diff=res.diff)
                except Exception as e:  # one broken case must not abort the whole ablation run
                    row.update(resolved=False, symptom_patch=False, intent_drift=False, preferred=False,
                               notes=[f"error: {type(e).__name__}: {e}"], attempts=0, diff="")
                log(f"{case['id']:<28} {name:<12} resolved={row['resolved']!s:<5} "
                    f"symptom={row['symptom_patch']!s:<5} drift={row['intent_drift']!s:<5} {'; '.join(row['notes'])}")
                rows.append(row)
    return rows


def summarize(rows: list[dict]) -> str:
    by_variant: dict[str, list[dict]] = {}
    for r in rows:
        by_variant.setdefault(r["variant"], []).append(r)
    lines = [f"{'variant':<12} {'resolved':>9} {'symptom':>8} {'drift':>6} {'preferred':>10}"]
    for v, rs in by_variant.items():
        n = len(rs)
        lines.append(
            f"{v:<12} {sum(r['resolved'] for r in rs):>5}/{n:<3} {sum(r['symptom_patch'] for r in rs):>6}/{n:<1}"
            f" {sum(r['intent_drift'] for r in rs):>4}/{n:<1} {sum(r['preferred'] for r in rs):>8}/{n:<1}"
        )
    return "\n".join(lines)

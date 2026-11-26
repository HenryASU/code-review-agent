"""Resolve one review comment: intent -> grounding -> fix (tool loop) -> verify -> retry."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import prompts
from .checks import _changed_lines, apply_edits, check_no_change, regression_check, run_checks, run_tests, write_source
from .history import HistoryStore
from .llm import LLM, LLMError, Tool
from .models import (
    CheckResult,
    FixPlan,
    Precedent,
    RepoContext,
    Resolution,
    ReviewComment,
    ReviewerIntent,
    Verdict,
)
from .repomap import RepoIndex

SEARCH_MAX_HITS = 30
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".tox", "build", "dist"}


@dataclass
class Config:
    """Each stage can be switched off for ablations (see eval/)."""

    use_repo_map: bool = True
    use_history: bool = True
    use_intent: bool = True
    use_judge: bool = True
    # The pull request's title, description and diff, and the hunk the comment sits on, when the caller has them.
    use_pr_context: bool = True
    max_attempts: int = 2
    # Caps for one fix loop: turns, and input tokens (cached or not). A comment whose fix keeps failing a
    # check stops here instead of spending the run's budget.
    max_fix_turns: int = 12
    max_fix_input_tokens: int | None = 300_000
    precedents_k: int = 4
    # Shell command run in a scratch copy of the patched repo (e.g. "pytest -x -q tests/unit").
    # None disables the check; a suite that already fails before the fix is reported, not enforced.
    test_command: str | None = None
    test_timeout: int = 900


class Resolver:
    def __init__(
        self,
        index: RepoIndex,
        history: HistoryStore | None,
        llm: LLM,
        config: Config | None = None,
        log: Callable[[str], None] | None = None,
    ):
        self.index = index
        self.repo = index.repo
        self.history = history or HistoryStore()
        self.llm = llm
        self.config = config or Config()
        self.log = log or (lambda _msg: None)
        self._baseline_tests: bool | None = None
        # Removed/added text of fixes applied so far (see `apply`), so a later comment's contract can
        # count a change an earlier fix already made.
        self._applied: tuple[str, str] = ("", "")

    def baseline_tests_pass(self) -> bool:
        """Whether `test_command` passes on the unpatched repo. Run once and cached."""
        if self._baseline_tests is None:
            assert self.config.test_command
            self._baseline_tests, _ = run_tests(self.repo, {}, self.config.test_command, self.config.test_timeout)
            self.log(f"baseline tests: {'pass' if self._baseline_tests else 'FAIL'}")
        return self._baseline_tests

    # -- stages --------------------------------------------------------------

    def retrieve(self, comment: ReviewComment, context: RepoContext) -> list[Precedent]:
        if not self.config.use_history:
            return []
        # Short symbol names only: dotted module paths would match every thread from the same package.
        query = " ".join([comment.body, *(s.name.rsplit(".", 1)[-1] for s in context.symbols)])
        return self.history.search(query, file=comment.file, k=self.config.precedents_k)

    def interpret(self, comment: ReviewComment, context: RepoContext, precedents_text: str) -> ReviewerIntent:
        if not self.config.use_intent:
            return ReviewerIntent(requested_action="other", directive=comment.body)
        return self.llm.parse(
            prompts.INTENT_SYSTEM,
            prompts.intent_user(comment, context.commented_code, precedents_text),
            ReviewerIntent,
        )

    def ground(self, comment: ReviewComment) -> RepoContext:
        if self.config.use_repo_map:
            return self.index.context_for(comment.file, comment.line, comment.end_line)
        return RepoContext(
            backend="none",
            commented_code=self.index.read_lines(comment.file, comment.line - 12, (comment.end_line or comment.line) + 12),
        )

    def tools(self) -> list[Tool]:
        tools = [
            Tool(
                "read_file",
                "Read a line range of a repository file (1-indexed, inclusive). Output is line-numbered.",
                {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer"},
                        "end_line": {"type": "integer"},
                    },
                    "required": ["path", "start_line", "end_line"],
                },
                lambda path, start_line, end_line: self.index.read_lines(path, start_line, min(end_line, start_line + 400)),
            ),
            Tool(
                "search_code",
                "Regex search across repository source files. Returns up to 30 `file:line: text` hits.",
                {"type": "object", "properties": {"pattern": {"type": "string"}}, "required": ["pattern"]},
                self._search_code,
            ),
        ]
        if self.config.use_repo_map:
            tools += [
                Tool(
                    "find_definition",
                    "Find where a symbol (function, class, method, field; dotted names allowed) is defined, via the repo map.",
                    {"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]},
                    lambda symbol: _fmt_locs(self.index.find_definition(symbol)),
                ),
                Tool(
                    "find_references",
                    "Find usages of a symbol across the repository, via the repo map.",
                    {"type": "object", "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]},
                    lambda symbol: _fmt_locs(self.index.find_references(symbol)),
                ),
            ]
        if self.config.use_history and len(self.history):
            tools.append(
                Tool(
                    "search_review_history",
                    "Search this project's past PR review threads and the changes that resolved them.",
                    {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                    lambda query: prompts.format_precedents(self.history.search(query, k=3)),
                )
            )
        return tools

    def _search_code(self, pattern: str) -> str:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ValueError(f"invalid regex: {e}") from e
        hits = []
        for path in sorted(self.repo.rglob("*")):
            if not path.is_file() or SKIP_DIRS.intersection(path.relative_to(self.repo).parts):
                continue
            try:
                lines = path.read_text().splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(lines, 1):
                if rx.search(line):
                    hits.append(f"{path.relative_to(self.repo)}:{i}: {line.strip()[:200]}")
                    if len(hits) >= SEARCH_MAX_HITS:
                        return "\n".join(hits)
        return "\n".join(hits)

    def judge(self, comment, intent, diff, plan) -> Verdict | None:
        if not self.config.use_judge:
            return None
        return self.llm.parse(prompts.JUDGE_SYSTEM, prompts.judge_user(comment, intent, diff, plan), Verdict)

    # -- orchestration -------------------------------------------------------

    def resolve(self, comment: ReviewComment) -> Resolution:
        if not self.config.use_pr_context:
            comment = comment.model_copy(update={"pr": None, "diff_hunk": None})
        context = self.ground(comment)
        self.log(f"repo map [{context.backend}]: {len(context.symbols)} symbols, "
                 f"{len(context.definitions)} defs, {len(context.references)} refs")
        precedents = self.retrieve(comment, context)
        precedents_text = prompts.format_precedents(precedents)
        self.log(f"precedents: {[(p.pr, p.score) for p in precedents]}")
        intent = self.interpret(comment, context, precedents_text)
        self.log(f"intent: {intent.requested_action} — {intent.directive}")

        related = {d.file for d in context.definitions}
        checks: list[CheckResult] = []
        diff, plan, verdict, feedback = "", None, None, None

        def validate(p: FixPlan) -> str | None:
            nonlocal checks, diff
            if p.outcome == "no_change":
                checks, diff = check_no_change(self.repo, comment, intent, p), ""
            else:
                checks, diff = run_checks(self.repo, comment, intent, p.edits, related, earlier=self._applied)
                # Tests are the expensive check: only run them on a plan that passes everything else.
                if self.config.test_command and all(c.passed for c in checks):
                    checks.append(self._test_check(p))
            failed = [c for c in checks if not c.passed]
            return "\n".join(f"- {c.name}: {c.detail}" for c in failed) or None

        attempt, previous = 0, None
        for attempt in range(1, self.config.max_attempts + 1):
            try:
                plan = self.llm.run_tools(
                    prompts.FIX_SYSTEM,
                    prompts.fix_user(comment, intent, context, precedents_text, feedback),
                    self.tools(),
                    submit_name="submit_fix_plan",
                    submit_schema=FixPlan,
                    validate=validate,
                    on_event=lambda name, detail: self.log(f"  tool {name}: {detail}"),
                    max_turns=self.config.max_fix_turns,
                    max_input_tokens=self.config.max_fix_input_tokens,
                )
                verdict = self.judge(comment, intent, diff, plan)
            except LLMError as e:
                if previous is None:
                    raise
                # A retry that fails outright must not throw away the earlier, checks-passing attempt.
                self.log(f"attempt {attempt} failed ({e}); keeping attempt {attempt - 1}")
                plan, diff, checks, verdict = previous
                attempt -= 1
                break
            previous = (plan, diff, list(checks), verdict)
            if verdict is None or (verdict.addresses_request and verdict.fixes_root_cause and verdict.scope_ok):
                break
            feedback = verdict.reasoning
            self.log(f"judge rejected attempt {attempt}: {feedback}")

        return Resolution(
            comment=comment, intent=intent, context=context, precedents=precedents,
            plan=plan, diff=diff, checks=checks, verdict=verdict, attempts=attempt,
        )

    def _test_check(self, plan: FixPlan) -> CheckResult:
        """Called only after `edits_apply` passed, so the edits are known to apply."""
        command = self.config.test_command
        assert command
        patched = run_tests(self.repo, apply_edits(self.repo, plan.edits), command, self.config.test_timeout)
        return regression_check(self.baseline_tests_pass(), patched, command)

    def apply(self, resolution: Resolution) -> list[str]:
        if resolution.plan is None:
            return []
        files = apply_edits(self.repo, resolution.plan.edits)
        removed, added = [self._applied[0]], [self._applied[1]]
        for name, (before, after) in files.items():
            write_source(self.repo / name, after)
            _, r, a = _changed_lines(before, after)
            removed.append(r)
            added.append(a)
        self._applied = ("\n".join(removed), "\n".join(added))
        return list(files)


def _fmt_locs(locs) -> str:
    return "\n".join(f"{l.file}:{l.line}  {l.snippet}" for l in locs)

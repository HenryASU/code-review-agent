"""Data types shared across the pipeline.

The central idea: a review comment is turned into an explicit `ReviewerIntent`
*before* any code is read for fixing, and every candidate fix is checked
against that intent afterwards. The two failure modes we target are

* symptom patching  — right lines, shallow fix (bump max_length instead of changing the type)
* intent drift      — right lines, different problem (fix numeric types when asked to swap simplify→trigsimp)
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PullRequestContext(BaseModel):
    """The pull request a comment was left on: what the author was trying to do and what they changed."""

    title: str = ""
    description: str = ""
    changed_files: list[str] = Field(default_factory=list)
    file_patch: str | None = Field(default=None, description="The PR's diff for the commented file.")


class ReviewComment(BaseModel):
    """A single inline review comment, as a reviewer left it."""

    file: str = Field(description="Repo-relative path the comment is anchored to.")
    line: int = Field(description="1-indexed line the comment is anchored to.")
    end_line: int | None = Field(default=None, description="Last line of a multi-line comment range.")
    body: str
    diff_hunk: str | None = None
    author: str | None = None
    pr: PullRequestContext | None = None


RequestedAction = Literal[
    "replace_api",       # swap one call/function/class for another the reviewer named
    "change_type",       # change a field/variable/return type
    "fix_bug",           # behaviour is wrong; reviewer describes the symptom
    "add_handling",      # missing validation / error / edge-case handling
    "refactor",          # restructure without behaviour change
    "rename",
    "remove",
    "style",
    "question",          # reviewer is asking, not requesting a change
    "other",
]


class ReviewerIntent(BaseModel):
    """What the reviewer actually asked for — extracted before any fixing happens."""

    requested_action: RequestedAction
    directive: str = Field(description="One sentence, in the reviewer's own terms, of the change requested.")
    explicit_targets: list[str] = Field(
        default_factory=list,
        description="Identifiers/APIs the reviewer named that the fix must touch (e.g. 'simplify', 'trigsimp', 'max_length').",
    )
    must_introduce: list[str] = Field(
        default_factory=list,
        description="Identifiers/APIs the reviewer explicitly wants to appear after the fix (e.g. 'trigsimp').",
    )
    must_remove: list[str] = Field(
        default_factory=list,
        description="Identifiers/APIs the reviewer explicitly wants gone after the fix (e.g. 'simplify').",
    )
    reported_symptom: str | None = Field(
        default=None, description="Observable problem the reviewer describes, if any (e.g. 'values get truncated')."
    )
    out_of_scope: list[str] = Field(
        default_factory=list,
        description="Plausible-looking nearby changes the reviewer did NOT ask for.",
    )
    is_ambiguous: bool = False
    clarifying_question: str | None = None


class SymbolInfo(BaseModel):
    name: str
    kind: str | None = None
    file: str
    line: int
    signature: str | None = None
    doc: str | None = None


class CodeLocation(BaseModel):
    file: str
    line: int
    snippet: str


class RepoContext(BaseModel):
    """Grounding from the repo map (SCIP index or LSP-style static analysis)."""

    backend: str
    commented_code: str
    symbols: list[SymbolInfo] = Field(default_factory=list)
    definitions: list[CodeLocation] = Field(default_factory=list)
    references: list[CodeLocation] = Field(default_factory=list)


class Precedent(BaseModel):
    """A past review comment and how it was resolved."""

    pr: int | str
    file: str
    comment: str
    resolution: str | None = Field(default=None, description="Diff or description of the change that resolved it.")
    discussion: list[str] = Field(default_factory=list)
    score: float = 0.0


class Edit(BaseModel):
    file: str
    old: str = Field(description="Exact text to replace; must occur exactly once in the file.")
    new: str


FixOutcome = Literal[
    "edit",       # the comment warrants a code change; `edits` carries it
    "no_change",  # the comment warrants no code change; `no_change_reason` says why and `edits` is empty
]


class FixPlan(BaseModel):
    """The agent's final answer."""

    outcome: FixOutcome = Field(
        default="edit",
        description="'edit' to change code, or 'no_change' when the comment needs no code change "
        "(a question the code already answers, a request already satisfied, a suggestion that would be wrong here).",
    )
    no_change_reason: str | None = Field(
        default=None, description="Required when outcome is 'no_change': why no edit is the right resolution."
    )
    restated_request: str = Field(description="What the reviewer asked for, restated.")
    root_cause: str = Field(description="The underlying cause the fix addresses.")
    why_not_symptom_fix: str = Field(
        description="The tempting shallow fix nearby, and why it does not resolve the root cause or request."
    )
    evidence: list[str] = Field(
        default_factory=list, description="Repo-map facts or precedents that support this diagnosis."
    )
    edits: list[Edit] = Field(default_factory=list, description="Must be empty when outcome is 'no_change'.")
    follow_ups: list[str] = Field(
        default_factory=list, description="Changes that are needed elsewhere (migrations, callers) but not made here."
    )


class CheckResult(BaseModel):
    name: str
    passed: bool
    detail: str = ""


class Verdict(BaseModel):
    """Judgement of a candidate fix against the reviewer intent."""

    addresses_request: bool
    fixes_root_cause: bool
    scope_ok: bool
    reasoning: str


class Resolution(BaseModel):
    comment: ReviewComment
    intent: ReviewerIntent
    context: RepoContext
    precedents: list[Precedent]
    plan: FixPlan | None
    diff: str
    checks: list[CheckResult]
    verdict: Verdict | None
    attempts: int

    @property
    def no_change(self) -> bool:
        return self.plan is not None and self.plan.outcome == "no_change"

    @property
    def accepted(self) -> bool:
        return (
            self.plan is not None
            and all(c.passed for c in self.checks)
            and (self.verdict is None
                 or (self.verdict.addresses_request and self.verdict.fixes_root_cause and self.verdict.scope_ok))
        )

"""Command-line entry point.

  crfix context  --repo R --file F --line N --comment TEXT     # offline: show grounding (no API calls)
  crfix resolve  --repo R --file F --line N --comment TEXT     # propose a fix (add --apply to write it)
  crfix harvest  OWNER/REPO --out history.jsonl                # build review history from GitHub
  crfix eval     [--cases eval/cases.json] [--variants full,baseline]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import prompts
from .history import HistoryStore
from .llm import BACKENDS, DEFAULT_MODEL
from .models import ReviewComment


def _comment(args) -> ReviewComment:
    body = args.comment if args.comment != "-" else sys.stdin.read()
    return ReviewComment(file=args.file, line=args.line, end_line=args.end_line, body=body)


def _add_comment_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--repo", default=".", help="repository root")
    p.add_argument("--file", required=True, help="repo-relative path of the commented file")
    p.add_argument("--line", type=int, required=True)
    p.add_argument("--end-line", type=int)
    p.add_argument("--comment", required=True, help="review comment text, or - to read stdin")
    p.add_argument("--history", help="review history JSONL (default: <repo>/history.jsonl if present)")
    p.add_argument("--scip", help="`scip print --json` output (default: <repo>/index.scip.json if present)")


def _load(args):
    from .repomap import open_index

    repo = Path(args.repo).resolve()
    history_path = Path(args.history) if args.history else repo / "history.jsonl"
    return repo, open_index(repo, args.scip), HistoryStore.load(history_path)


def cmd_context(args) -> int:
    from .pipeline import Config, Resolver

    _, index, history = _load(args)
    resolver = Resolver(index, history, llm=None, config=Config())  # type: ignore[arg-type]
    comment = _comment(args)
    ctx = resolver.ground(comment)
    precedents = resolver.retrieve(comment, ctx)
    print(f"# repo map ({ctx.backend})\n\n{ctx.commented_code}\n")
    print("## symbols on commented lines")
    for s in ctx.symbols:
        print(f"  {s.name} [{s.kind}] -> {s.file}:{s.line}")
    print("## definitions")
    for d in ctx.definitions:
        print(f"  {d.file}:{d.line}  {d.snippet}")
    print("## references")
    for r in ctx.references:
        print(f"  {r.file}:{r.line}  {r.snippet}")
    print(f"\n# precedents ({len(history)} threads indexed)\n")
    print(prompts.format_precedents(precedents) or "(none)")
    return 0


def cmd_resolve(args) -> int:
    from .llm import make_llm
    from .pipeline import Config, Resolver

    _, index, history = _load(args)
    config = Config(use_history=not args.no_history, use_repo_map=not args.no_repo_map,
                    use_judge=not args.no_judge, max_attempts=args.attempts,
                    test_command=args.test_cmd, test_timeout=args.test_timeout)
    llm = make_llm(args.backend, model=args.model, effort=args.effort)
    resolver = Resolver(index, history, llm, config, log=lambda m: print(f"[crfix] {m}", file=sys.stderr))
    res = resolver.resolve(_comment(args))

    if args.json:
        print(res.model_dump_json(indent=2))
    else:
        plan = res.plan
        print(f"Request     : {res.intent.directive}")
        if res.no_change:
            print(f"Outcome     : no change needed — {plan.no_change_reason}")
        elif plan:
            print(f"Root cause  : {plan.root_cause}")
            print(f"Not the fix : {plan.why_not_symptom_fix}")
            for ev in plan.evidence:
                print(f"Evidence    : {ev}")
        for c in res.checks:
            print(f"Check       : {'PASS' if c.passed else 'FAIL'} {c.name} {c.detail}")
        if res.verdict:
            v = res.verdict
            print(f"Judge       : request={v.addresses_request} root_cause={v.fixes_root_cause} scope={v.scope_ok}")
        print()
        print(res.diff or ("(no change needed)" if res.no_change else "(no diff)"))
        if plan and plan.follow_ups:
            print("Follow-ups:\n" + "\n".join(f"  - {f}" for f in plan.follow_ups))
    print(f"[crfix] tokens: {llm.usage}", file=sys.stderr)

    if args.apply:
        if not res.accepted:
            print("[crfix] not applying: fix did not pass checks", file=sys.stderr)
            return 2
        written = resolver.apply(res)
        print(f"[crfix] wrote {', '.join(written)}" if written else "[crfix] nothing to write", file=sys.stderr)
    return 0 if res.accepted else 2


def cmd_harvest(args) -> int:
    from .history.github import GitHubHarvester

    store = HistoryStore.load(args.out)
    got = GitHubHarvester(args.repo).harvest(
        limit=args.limit, progress=lambda n, k: print(f"PR #{n}: {k} threads", file=sys.stderr)
    )
    added = sum(store.add(p) for p in got)
    store.save(args.out)
    print(f"{added} new threads ({len(got) - added} already stored); {len(store)} total in {args.out}")
    return 0


def cmd_eval(args) -> int:
    from .evaluate import run_eval, summarize
    from .llm import make_llm

    rows = run_eval(Path(args.cases), args.variants.split(","), make_llm(args.backend, model=args.model, effort=args.effort))
    print()
    print(summarize(rows))
    if args.out:
        Path(args.out).write_text(json.dumps(rows, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="crfix", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("context", help="show repo-map grounding and retrieved precedents (no API calls)")
    _add_comment_args(p)
    p.set_defaults(fn=cmd_context)

    p = sub.add_parser("resolve", help="propose a fix for one review comment")
    _add_comment_args(p)
    p.add_argument("--apply", action="store_true", help="write the fix if it passes all checks")
    p.add_argument("--json", action="store_true")
    p.add_argument("--no-history", action="store_true")
    p.add_argument("--no-repo-map", action="store_true")
    p.add_argument("--no-judge", action="store_true")
    p.add_argument("--attempts", type=int, default=2)
    p.add_argument("--test-cmd", help="shell command run on a scratch copy of the patched repo; "
                   "a regression is fed back to the fix agent (e.g. 'pytest -x -q tests')")
    p.add_argument("--test-timeout", type=int, default=900, help="seconds per test run")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--backend", default="claude-code", choices=BACKENDS,
                   help="api: Messages API (ANTHROPIC_API_KEY); claude-code: `claude -p` on a Claude subscription")
    p.set_defaults(fn=cmd_resolve)

    p = sub.add_parser("harvest", help="collect resolved review threads from GitHub")
    p.add_argument("repo", help="OWNER/REPO")
    p.add_argument("--out", default="history.jsonl")
    p.add_argument("--limit", type=int, default=50, help="merged PRs to scan")
    p.set_defaults(fn=cmd_harvest)

    p = sub.add_parser("eval", help="run the evaluation cases across pipeline variants")
    p.add_argument("--cases", default="eval/cases.json")
    p.add_argument("--variants", default="full,baseline")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--backend", default="claude-code", choices=BACKENDS,
                   help="api: Messages API (ANTHROPIC_API_KEY); claude-code: `claude -p` on a Claude subscription")
    p.add_argument("--out", help="write per-run rows (with diffs) as JSON")
    p.set_defaults(fn=cmd_eval)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except Exception as e:
        if hint := _error_hint(e):
            print(f"crfix: {hint}", file=sys.stderr)
            return 1
        raise


AUTH_HINT = (
    "no Anthropic API credential found. `crfix resolve` and `crfix eval` call the API directly and need "
    "ANTHROPIC_API_KEY (or an `ant auth login` profile). To use a Claude subscription instead, pass "
    "`--backend claude-code`. "
    "`crfix context` needs no credential."
)


def _error_hint(e: Exception) -> str | None:
    """One-line explanations for the failures a first-time user hits, instead of a traceback."""
    from .llm import LLMError

    if isinstance(e, TypeError) and "Could not resolve authentication method" in str(e):
        return AUTH_HINT
    if type(e).__name__ == "AuthenticationError":  # anthropic.AuthenticationError: key present but rejected
        return f"the Anthropic API rejected the credential ({e}). Check ANTHROPIC_API_KEY."
    if isinstance(e, LLMError):
        return f"model call failed: {e}"
    if isinstance(e, FileNotFoundError):
        return f"file not found: {e.filename}"
    return None


if __name__ == "__main__":
    raise SystemExit(main())

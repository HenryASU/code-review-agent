"""Track B on c-CRAB: crfix resolves the published Claude Code reviews, then the hidden tests score the result.

The baseline cell (Claude Code reviews + stock resolver) is already published in the c-CRAB dataset
(`raw_results_compressed/results_eval_claude-code.zip`), run with claude-sonnet-4-6. So this script
runs only the crfix cell, on the same reviews, the same tests and the same model, and mirrors the stock
scoring in `run_tool_eval.py`:

  reset to head_commit -> pip install -e . --no-deps -> resolve -> (no diff: every test fails)
  -> pip install -e . --no-deps -> each successful Stage-3 test, run alone with
  `python -m pytest <file> -x -v --tb=short --no-header -c /dev/null -p no:cacheprovider`

The stock resolver gets all findings in one Claude Code prompt. crfix resolves one comment at a time,
so here findings are resolved in turn, bottom-up per file, applying each accepted fix before the next.

Usage:
  python validation/run_trackb.py --data CCRAB_DATA --stage4 STAGE4_JSONL --work WORKDIR \
      [--model claude-sonnet-4-6] [--budget-usd 90] [--replay-baseline] [--jobs 1] INSTANCE_ID|all ...

CCRAB_DATA holds the unzipped testgen_combined/, reviews_combined/ and results_eval_claude-code/.
`--replay-baseline` applies the published stock diff instead of running crfix (no API calls): a parity
check that this harness reproduces the published scores.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from crfix.history import HistoryStore
from crfix.history.github import GitHubHarvester
from crfix.llm import BACKENDS, make_llm
from crfix.models import PullRequestContext, ReviewComment
from crfix.pipeline import Config, Resolver
from crfix.repomap import open_index

OUT = Path(__file__).parent / "results" / "trackb"
PRICES = {  # USD per 1M tokens (input, output)
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-opus-5": (5.0, 25.0),
}
INSTALL_TIMEOUT = 1800
PYTEST = "python -m pytest {path} -x -v --tb=short --no-header -c /dev/null -p no:cacheprovider"


def cost_usd(usage: dict | None, model: str) -> float:
    """Price a usage dict. Cache writes cost 1.25x input, cache reads 0.1x input."""
    u, (p_in, p_out) = usage or {}, PRICES[model]
    return (u.get("input_tokens", 0) * p_in + u.get("cache_creation_input_tokens", 0) * p_in * 1.25
            + u.get("cache_read_input_tokens", 0) * p_in * 0.1 + u.get("output_tokens", 0) * p_out) / 1e6


class Budget:
    """Spend guard, checked before every finding, so a run stops cleanly near the cap.

    With a ledger file, every process of every concurrent run adds its spend to that one file (under a
    file lock) and stops once the shared total reaches the cap. Without one, each process has its own cap.
    """

    def __init__(self, cap_usd: float, model: str, already_spent: float, ledger: Path | None = None):
        self.cap, self.model, self.spent, self.ledger = cap_usd, model, already_spent, ledger
        self.lock = threading.Lock()

    def _locked(self, delta: float) -> float:
        import fcntl
        import os
        fd = os.open(self.ledger, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            total = float(os.read(fd, 64).decode().strip() or 0) + delta
            if delta:
                data = f"{total:.6f}\n".encode()
                os.lseek(fd, 0, os.SEEK_SET)
                os.ftruncate(fd, 0)
                os.write(fd, data)  # unbuffered: on disk before the lock is released
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        return total

    def add(self, usage: dict) -> None:
        with self.lock:
            delta = cost_usd(usage, self.model)
            self.spent = self._locked(delta) if self.ledger else self.spent + delta

    def exhausted(self) -> bool:
        total = self._locked(0.0) if self.ledger else self.spent
        return total >= self.cap


# -- data ---------------------------------------------------------------------


def _truthy(v) -> bool:
    return v is True or str(v).lower() == "true"


def load(data: Path, stage4: Path) -> dict[str, dict]:
    recs = {}
    for line in filter(None, stage4.read_text().split("\n")):
        rec = json.loads(line)
        iid = rec["instance_id"]
        base = {
            "rec": rec,
            "tests": data / "testgen_combined/testgen_combined" / iid / "result.json",
            "review": data / "reviews_combined/reviews_combined/claude-code" / iid / "result.json",
            "published": data / "results_eval_claude-code/results_eval_claude-code" / iid / "result.json",
        }
        if base["tests"].exists():  # reviews and published scores exist only for the 184 final cases
            recs[iid] = base
    return recs


def human_findings(rec: dict) -> list[dict]:
    """The original human review comments, in the same shape as Claude Code's findings.

    Only the reviewers' turns are kept: `@author:` replies ("Done.") were written after the fix."""
    out = []
    for c in rec.get("reference_review_comments") or []:
        turns = re.split(r"(?m)^(@\w+):\n", c.get("text") or "")
        kept = [b.strip() for who, b in zip(turns[1::2], turns[2::2]) if who != "@author"]
        out.append({"file": c.get("path"), "line": c.get("original_line") or c.get("line"), "type": "human",
                    "description": "\n\n".join(kept) if kept else (c.get("text") or "").strip(),
                    "diff_hunk": c.get("diff_hunk")})
    return out


_ANSI = re.compile(r"\x1b\]8;;[^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-z]")


def parse_coderabbit_plain(raw: str) -> list[dict]:
    """Findings from `coderabbit review --plain` as printed by CLI 0.9.x.

    Each finding is a block between rule lines: `severity [Category]`, then `-> file:line` (a terminal
    hyperlink), then the text. c-CRAB's parser expects an older `File:/Line:` layout and finds nothing here."""
    out = []
    for block in re.split(r"(?m)^\s*─{10,}\s*$", _ANSI.sub("", raw)):
        m = re.match(r"\s*(\w+) \[([^\]\n]+)\]\s*\n\s*→ (\S+?)(?::(\d+))?(?:-\d+)?\s*\n(.*)", block, re.S)
        if not m:
            continue
        body = "\n".join(l.strip() for l in m.group(5).strip().split("\n"))
        out.append({"file": m.group(3), "line": int(m.group(4)) if m.group(4) else None,
                    "type": f"{m.group(1)}: {m.group(2)}", "comment": re.sub(r"\n{3,}", "\n\n", body),
                    "proposed_fix": None})
    return out


def coderabbit_findings(path: Path) -> list[dict]:
    """CodeRabbit's findings for one instance, in the shape of Claude Code's.

    `path` is `<dir>/<instance>/result.json` as written by c-CRAB's `run_batch_baselines.py --tools coderabbit`.
    The raw `coderabbit.txt` next to it is parsed first (c-CRAB's own parse finds nothing with CLI 0.9.x);
    its stored findings are the fallback. A proposed fix is appended to the description, as a suggestion in
    a human comment would be."""
    raw = path.with_name("coderabbit.txt")
    found = parse_coderabbit_plain(raw.read_text()) if raw.exists() else []
    if not found:
        found = ((json.loads(path.read_text()).get("tools") or {}).get("coderabbit") or {}).get("findings") or []
    out = []
    for f in found:
        text = (f.get("comment") or "").strip()
        if f.get("proposed_fix"):
            text += "\n\nCodeRabbit's proposed fix:\n" + f["proposed_fix"].strip()
        if f.get("file") and text:
            out.append({"file": f["file"], "line": f.get("line"), "type": f.get("type") or "coderabbit",
                        "description": text})
    return out


def validated_indices(tests_path: Path, rec: dict) -> set[int]:
    """Indices of the tests whose comment survived c-CRAB's validation stage (the paper's 234 tests).

    The released scores count every Stage-3 test of a final instance (458), including tests for comments
    that failed validation. A test is matched to its comment by text, since `comment_index` does not index
    `reference_review_comments`. Only meaningful when `rec` comes from the Stage-4 (final) file."""
    def norm(t: str) -> str:
        return re.sub(r"\s+", " ", t or "").strip()

    kept = {norm(c.get("text")) for c in rec.get("reference_review_comments") or []}
    results = json.loads(tests_path.read_text()).get("results", [])
    return {i for i, e in enumerate(results) if norm(e.get("comment_text")) in kept}


# -- what crfix is given besides the comment ------------------------------------------------------


def file_patch(patch: str, path: str) -> str:
    """The part of a unified diff that touches `path`."""
    parts = re.split(r"(?m)^(?=diff --git )", patch or "")
    return "".join(p for p in parts if p.startswith(f"diff --git a/{path} b/"))


def pr_context(rec: dict, path: str) -> PullRequestContext:
    """The PR as the reviewer saw it: title, description, files and diff at the reviewed (head) commit."""
    patch = (rec.get("commit_to_review") or {}).get("patch_to_review") or ""
    files = re.findall(r"(?m)^diff --git a/(\S+) b/", patch)
    return PullRequestContext(title=rec.get("title") or "", description=rec.get("body") or "",
                              changed_files=files, file_patch=file_patch(patch, path) or None)


def hunk_for(patch: str, line: int) -> str | None:
    """The hunk of a one-file diff whose new-side range contains `line`: what a GitHub comment is attached to."""
    hunks = re.split(r"(?m)^(?=@@ )", patch or "")
    for h in hunks:
        m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", h)
        if m and int(m.group(1)) <= line < int(m.group(1)) + int(m.group(2) or 1):
            return h[:4000]
    return None


def resolve_path(repo: Path, name: str) -> str | None:
    """`name` as a repo-relative path. Some reviews give only a file name (`ssh.py`); use it when exactly one
    file in the repository has that name."""
    if (repo / name).is_file():
        return name
    if "/" in name:
        return None
    hits = [p for p in repo.rglob(name) if p.is_file() and ".git" not in p.relative_to(repo).parts]
    return str(hits[0].relative_to(repo)) if len(hits) == 1 else None


def history_for(rec: dict, prs: int, cache: Path, log) -> HistoryStore:
    """Review threads from up to `prs` of the project's PRs merged before this PR was opened (no leakage of this
    PR's own resolution). Cached per repo and cutoff. Needs GITHUB_TOKEN; without it, returns an empty store."""
    if prs <= 0:
        return HistoryStore()
    cutoff = rec.get("created_at") or ""
    path = cache / f"{rec['repo'].replace('/', '__')}__{cutoff[:19].replace(':', '')}__{prs}.jsonl"
    if path.exists():
        return HistoryStore.load(path)
    if not os.environ.get("GITHUB_TOKEN"):
        log("history: GITHUB_TOKEN not set; running without review history")
        return HistoryStore()
    try:
        store = HistoryStore()
        for p in GitHubHarvester(rec["repo"]).harvest(limit=prs, merged_before=cutoff):
            store.add(p)
    except Exception as e:  # noqa: BLE001 — history is an aid; a failed harvest must not sink the instance
        log(f"history: harvest failed ({type(e).__name__}: {str(e)[:200]}); running without it")
        return HistoryStore()
    cache.mkdir(parents=True, exist_ok=True)
    store.save(path)
    log(f"history: {len(store)} threads from PRs merged before {cutoff[:10]}")
    return store


def stage3_tests(path: Path) -> list[tuple[int, str]]:
    """Same selection as run_tool_eval.get_stage3_tests: every entry with success=True, by index."""
    results = json.loads(path.read_text()).get("results", [])
    return [(i, e["test_code"]) for i, e in enumerate(results) if _truthy(e.get("success"))]


# -- docker -------------------------------------------------------------------


def sh(cmd: list[str], timeout: int = 600, input: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=input)


class Container:
    def __init__(self, image: str, name: str):
        self.image, self.name = image, name

    def __enter__(self):
        sh(["docker", "rm", "-f", self.name])
        r = sh(["docker", "run", "-d", "--name", self.name, "--workdir", "/workspace", self.image, "sleep", "infinity"])
        if r.returncode:
            raise RuntimeError(f"docker run failed: {r.stderr[:500]}")
        return self

    def __exit__(self, *exc):
        sh(["docker", "rm", "-f", self.name])

    def run(self, command: str, timeout: int = 300, input: str | None = None) -> subprocess.CompletedProcess:
        flags = ["-i"] if input is not None else []
        try:
            return sh(["docker", "exec", *flags, self.name, "bash", "-lc", command], timeout=timeout, input=input)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(command, 124, "", f"timed out after {timeout}s")

    def put(self, text: str, dest: str) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write(text)
        try:
            sh(["docker", "cp", f.name, f"{self.name}:{dest}"])
        finally:
            Path(f.name).unlink(missing_ok=True)


def install(c: Container) -> None:
    """`pip install -e . --no-deps`, waited out in full.

    A first install can rebuild every C extension (pandas: ~10 minutes). A `docker exec` that times out
    leaves pip running inside the container, so the tests would import half-built extensions."""
    r = c.run("pip install -e . --no-deps --quiet", timeout=INSTALL_TIMEOUT)
    if r.returncode == 124:
        raise RuntimeError(f"pip install -e . did not finish within {INSTALL_TIMEOUT}s")


def image_for(iid: str) -> str:
    """The published image, unless one was built locally with c-CRAB's `execution.build_swe_care`.

    The 155 cases dropped from the final benchmark have no published image, so they are built locally.
    The builder tags them `reviewbench/<org>__<repo>:py<ver>-pr<N>` (or `reviewbench/<slug>:latest`)."""
    slug = iid.split("@")[0].lower()
    repo, number = slug.rsplit("-", 1)
    r = sh(["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"])
    for tag in r.stdout.split():
        name, _, version = tag.partition(":")
        if (name == f"reviewbench/{repo}" and version.endswith(f"-pr{number}")) or name == f"reviewbench/{slug}":
            return tag
    return f"ghcr.io/c-crab-benchmark/{slug}:latest"


def pull(image: str) -> None:
    if sh(["docker", "image", "inspect", image]).returncode == 0:
        return
    for attempt in range(3):
        r = sh(["docker", "pull", image], timeout=3600)
        if r.returncode == 0:
            return
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"pull failed: {r.stderr[-500:]}")


# -- crfix --------------------------------------------------------------------


def resolve_findings(repo: Path, findings: list[dict], model: str, budget: Budget, log,
                     config: Config | None = None, backend: str = "api", rec: dict | None = None,
                     history: HistoryStore | None = None) -> tuple[list[dict], dict]:
    llm = make_llm(backend, model=model, effort="high")
    resolver = Resolver(open_index(repo), history or HistoryStore(), llm, config or Config(), log=log)
    rows = []
    # Bottom-up per file, so an accepted edit does not shift the lines later findings point at.
    order = sorted(range(len(findings)), key=lambda k: (findings[k].get("file") or "", -(findings[k].get("line") or 0)))
    for k in order:
        f = findings[k]
        row = {"finding_index": k, "file": f.get("file"), "line": f.get("line"), "type": f.get("type")}
        rows.append(row)
        if budget.exhausted():
            row["skipped"] = "budget exhausted"
            continue
        path = resolve_path(repo, f["file"]) if f.get("file") else None
        if not path:
            row["skipped"] = "file not in repository"
            continue
        if path != f["file"]:
            row["resolved_path"] = path
        line = int(f.get("line") or 1)
        body = f.get("description") or ""
        if f.get("suggestion"):
            body += f"\n\nSuggested fix: {f['suggestion']}"
        before = dict(llm.usage)
        t0 = time.time()
        try:
            pr = pr_context(rec, path) if rec else None
            hunk = f.get("diff_hunk") or (hunk_for(pr.file_patch, line) if pr and pr.file_patch else None)
            res = resolver.resolve(ReviewComment(file=path, line=line, body=body, diff_hunk=hunk, pr=pr))
            row.update(
                accepted=res.accepted, no_change=res.no_change, attempts=res.attempts,
                checks=[c.model_dump() for c in res.checks],
                verdict=res.verdict.model_dump() if res.verdict else None,
                intent=res.intent.model_dump(), diff=res.diff,
            )
            if res.accepted and not res.no_change:
                row["written"] = resolver.apply(res)
        except Exception as e:  # noqa: BLE001 — one failing finding must not sink the instance
            row["error"] = f"{type(e).__name__}: {e}"[:1500]
        delta = {key: llm.usage[key] - before[key] for key in llm.usage}
        budget.add(delta)
        row.update(tokens=delta, seconds=round(time.time() - t0, 1))
    return rows, llm.usage


# -- one instance -------------------------------------------------------------


def run_instance(iid: str, src: dict, args, budget: Budget) -> dict:
    out_dir = run_dir(args) / iid
    previous = json.loads((out_dir / "result.json").read_text()) if (out_dir / "result.json").exists() else None
    if previous and not args.rescore:
        return previous
    if args.rescore and not previous:
        print(f"[trackb] {iid}: nothing to rescore", file=sys.stderr)
        return {}
    out_dir.mkdir(parents=True, exist_ok=True)
    rec = src["rec"]
    head = rec["commit_to_review"]["head_commit"]
    tests = stage3_tests(src["tests"])
    if args.reviews == "human":
        findings = human_findings(rec)
    elif args.reviews == "coderabbit":
        cr = args.coderabbit_dir / iid.replace("/", "__") / "result.json"
        if not cr.exists():
            print(f"[trackb] {iid}: no CodeRabbit review at {cr}", file=sys.stderr)
            return {}
        findings = coderabbit_findings(cr)
    else:
        findings = json.loads(src["review"].read_text())["tools"]["claude-code"].get("findings", [])
    published = json.loads(src["published"].read_text()) if src["published"].exists() else {}
    log_lines: list[str] = []
    log = lambda m: log_lines.append(f"{time.strftime('%H:%M:%S')} {m}")  # noqa: E731
    replay = args.replay_baseline or args.replay_gold
    result = {"instance_id": iid, "model": None if replay else args.model,
              "mode": "replay-baseline" if args.replay_baseline else "replay-gold" if args.replay_gold else "crfix",
              "num_findings": len(findings), "num_tests": len(tests),
              "reviews": args.reviews,
              "published_baseline": {k: published.get(k) for k in ("model", "num_tests", "num_tests_passed", "test_pass_rate")}}
    image = image_for(iid)
    repo = Path(args.work) / iid.replace("@", "-")
    t0 = time.time()
    try:
        pull(image)
        with Container(image, f"crfix-{iid.replace('@', '-').lower()}") as c:
            r = c.run(f"git checkout --force {head} && git clean -fd --quiet", timeout=120)
            if r.returncode:
                raise RuntimeError(f"git checkout failed: {r.stderr[:500]}")
            install(c)

            if args.replay_baseline:
                diff = published.get("agent_diff") or ""
            elif args.replay_gold:
                # What the project actually merged after the review: if this fails the hidden tests, the image
                # (not the fixer) is broken, so a zero for crfix or stock there says nothing.
                merged = rec["merged_commit"]
                c.run(f"git cat-file -e {merged}^{{commit}} || git fetch --quiet origin {merged}", timeout=600)
                r = c.run(f"git diff --binary {head} {merged}", timeout=120)
                if r.returncode:
                    raise RuntimeError(f"no merged commit in the image: {r.stderr[:500]}")
                diff = r.stdout
            elif args.rescore:
                diff = previous.get("diff") or ""
                result.update(findings=previous.get("findings"), usage=previous.get("usage"),
                              rescored_from={k: previous.get(k) for k in ("num_tests_passed", "seconds", "error")})
            else:
                shutil.rmtree(repo, ignore_errors=True)
                repo.parent.mkdir(parents=True, exist_ok=True)
                r = sh(["docker", "cp", f"{c.name}:/workspace", str(repo)], timeout=1800)
                if r.returncode:
                    raise RuntimeError(f"docker cp failed: {r.stderr[:500]}")
                config = Config(max_fix_turns=args.max_turns, use_repo_map=not args.no_repo_map,
                                use_history=args.history_prs > 0, use_pr_context=not args.no_pr_context)
                history = history_for(rec, args.history_prs, Path(args.work) / "history", log)
                rows, usage = resolve_findings(repo, findings, args.model, budget, log, config, args.backend,
                                               rec=rec, history=history)
                result["config"] = {"max_fix_turns": config.max_fix_turns,
                                    "max_fix_input_tokens": config.max_fix_input_tokens,
                                    "use_repo_map": config.use_repo_map,
                                    "use_pr_context": config.use_pr_context,
                                    "history_prs": args.history_prs, "history_threads": len(history)}
                result.update(findings=rows, usage=usage)
                # Bytes, not text mode: text mode turns CRLF into LF and the diff no longer applies to CRLF files.
                diff = subprocess.run(["git", "-C", str(repo), "diff"], capture_output=True).stdout.decode(
                    "utf-8", errors="surrogateescape")

            result["diff"] = diff
            if not diff.strip():
                result["test_results"] = [{"comment_index": i, "test_passed": False, "error": "no changes"} for i, _ in tests]
            else:
                r = c.run("git apply --whitespace=nowarn -", timeout=60, input=diff)
                if r.returncode:
                    # Diffs saved before the bytes fix lost their CRs; line endings are not what is being scored.
                    r = c.run("git apply --whitespace=nowarn --ignore-whitespace -", timeout=60, input=diff)
                    result["applied_ignoring_whitespace"] = r.returncode == 0
                if r.returncode:
                    raise RuntimeError(f"git apply failed in container: {r.stderr[:500]}")
                install(c)
                tr = []
                for i, code in tests:
                    path = f"/workspace/test_review_comment_{i}.py"
                    c.put(code, path)
                    r = c.run(PYTEST.format(path=path), timeout=120)
                    tr.append({"comment_index": i, "test_passed": r.returncode == 0,
                               "test_output": (r.stdout + "\n" + r.stderr)[-3000:]})
                result["test_results"] = tr
    except Exception as e:  # noqa: BLE001
        result["error"] = f"{type(e).__name__}: {e}"[:2000]
        result["traceback"] = traceback.format_exc()[-3000:]
        result.setdefault("test_results", [{"comment_index": i, "test_passed": False, "error": "harness error"} for i, _ in tests])
    finally:
        shutil.rmtree(repo, ignore_errors=True)
        if not args.keep_images:
            sh(["docker", "rmi", "-f", image])
    passed = sum(t["test_passed"] for t in result["test_results"])
    validated = validated_indices(src["tests"], rec)
    for t in result["test_results"]:
        t["validated"] = t["comment_index"] in validated
    vt = [t for t in result["test_results"] if t["validated"]]
    result.update(num_validated_tests=len(vt), num_validated_tests_passed=sum(t["test_passed"] for t in vt))
    result.update(num_tests_passed=passed, test_pass_rate=passed / len(tests) if tests else 0.0,
                  seconds=round(time.time() - t0, 1), log=log_lines)
    if not result.get("error") and any(f.get("skipped") == "budget exhausted" for f in result.get("findings", [])):
        result["incomplete"] = "budget exhausted mid-instance"
    if result.get("incomplete") or (result.get("error") and "pull failed" in result["error"]):
        # Not a real attempt: leave no result.json, so a rerun retries this instance.
        (out_dir / "partial.json").write_text(json.dumps(result, indent=2))
    else:
        (out_dir / "result.json").write_text(json.dumps(result, indent=2))
    pb = result["published_baseline"]
    print(f"[trackb] {iid}: {passed}/{len(tests)}, validated {result['num_validated_tests_passed']}/"
          f"{result['num_validated_tests']} (published stock {pb['num_tests_passed']}/{pb['num_tests']})"
          f"{' ERROR ' + result['error'][:120] if result.get('error') else ''} · ${budget.spent:.2f} spent",
          file=sys.stderr, flush=True)
    return result


def run_dir(args) -> Path:
    if args.replay_baseline:
        return OUT / "replay"
    if args.replay_gold:
        return OUT / (f"gold-{args.tag}" if args.tag else "gold")
    # Subscription runs get their own folder: their prompts differ slightly (tool-name note) from API runs.
    name = args.model if args.backend == "api" else f"{args.model}-claude-code"
    if args.reviews == "coderabbit":  # a different review source is a different grid cell; never mix folders
        name += "-coderabbit"
    return OUT / (f"{name}-{args.tag}" if args.tag else name)


def spent_so_far(args) -> float:
    return sum(cost_usd(json.loads(f.read_text()).get("usage"), args.model) for f in run_dir(args).glob("*/*.json"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("instances", nargs="+")
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--stage4", required=True, type=Path)
    ap.add_argument("--work", required=True)
    ap.add_argument("--model", default="claude-sonnet-4-6", choices=sorted(PRICES))
    ap.add_argument("--budget-usd", type=float, default=90.0, help="stop starting new findings past this total spend")
    ap.add_argument("--replay-baseline", action="store_true")
    ap.add_argument("--replay-gold", action="store_true",
                    help="apply the merged change instead of running crfix (no model calls): checks the image itself")
    ap.add_argument("--rescore", action="store_true",
                    help="re-run only the scoring on the diff saved in an existing result.json (no API calls)")
    ap.add_argument("--keep-images", action="store_true")
    ap.add_argument("--jobs", type=int, default=1)
    ap.add_argument("--ledger", type=Path, help="shared spend file: --budget-usd then caps the total across "
                    "all processes and all concurrent runs that use this file")
    ap.add_argument("--backend", choices=BACKENDS, default="claude-code",
                    help="claude-code: run crfix through `claude -p` on a Claude subscription (spend is list-price equivalent)")
    ap.add_argument("--max-turns", type=int, default=Config().max_fix_turns, help="Config.max_fix_turns")
    ap.add_argument("--no-repo-map", action="store_true", help="ablation: turn the repo map off")
    ap.add_argument("--no-pr-context", action="store_true", help="ablation: hide the PR description, diff and hunk")
    ap.add_argument("--history-prs", type=int, default=30,
                    help="review history from this many earlier merged PRs (needs GITHUB_TOKEN); 0 turns it off")
    ap.add_argument("--tag", default="", help="suffix for the results folder, e.g. v2 -> claude-sonnet-4-6-v2")
    ap.add_argument("--reviews", choices=["claude-code", "human", "coderabbit"], default="claude-code",
                    help="review comments to resolve: Claude Code's published reviews, the original human ones, "
                         "or CodeRabbit's (needs --coderabbit-dir)")
    ap.add_argument("--coderabbit-dir", type=Path,
                    help="output dir of run_batch_baselines.py --tools coderabbit (<dir>/<instance>/result.json)")
    args = ap.parse_args()
    if args.reviews == "coderabbit" and not args.coderabbit_dir:
        ap.error("--reviews coderabbit needs --coderabbit-dir")
    recs = load(args.data, args.stage4)
    ids = sorted(recs) if args.instances == ["all"] else args.instances
    spent = 0.0 if args.replay_baseline else spent_so_far(args)
    jobs = max(1, min(args.jobs, len(ids)))
    print(f"[trackb] {len(ids)} instances, ${spent:.2f} already spent, cap ${args.budget_usd:.2f}, {jobs} jobs",
          file=sys.stderr)
    # Jedi is not thread-safe (threads deadlock on its shared inference subprocess), so jobs are processes,
    # each with an equal share of the remaining budget.
    share = args.budget_usd if args.ledger else max(0.0, args.budget_usd - spent) / jobs
    chunks = [ids[k::jobs] for k in range(jobs)]
    with ProcessPoolExecutor(jobs) as pool:
        list(pool.map(_worker, chunks, [args] * jobs, [share] * jobs))


def _worker(chunk: list[str], args, share: float) -> None:
    recs = load(args.data, args.stage4)
    budget = Budget(share, args.model, 0.0, args.ledger)
    for iid in chunk:
        run_instance(iid, recs[iid], args, budget)


if __name__ == "__main__":
    main()

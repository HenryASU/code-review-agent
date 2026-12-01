"""Fix CodeRabbit's reviews as they arrive: crfix and c-CRAB's stock resolver, one instance at a time.

Watches the output of collect_coderabbit.py. For every instance whose review is complete and has findings it
runs, in order, crfix (`run_trackb.py --reviews coderabbit`) and the stock resolver (`run_tool_eval.py
--tool coderabbit`), both against the same findings, tests and model. An instance with no findings needs no
fixer (nothing changes, so no test passes); it is counted as such when results are summarised.

Cells are skipped when their result.json exists, so it can be stopped and restarted. The stock resolver
needs a Claude credentials file to mount into its container; until `--credentials` exists it is skipped
and picked up on a later pass. Runs until every instance is reviewed and fixed, or `--idle-hours` pass
with nothing new.

Usage: python validation/cr_pipeline.py --ccrab CCRAB --data DATA [--set sample10 ...] [--no-stock] [--no-crfix]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from collect_coderabbit import instance_ids, reviewed  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def n_findings(cr_out: Path, iid: str) -> int:
    f = cr_out / iid.replace("/", "__") / "result.json"
    return len(json.loads(f.read_text())["tools"]["coderabbit"]["findings"]) if f.exists() else -1


def crfix_result(args, iid: str) -> Path:
    return REPO / f"validation/results/trackb/{args.model}-claude-code-coderabbit/{iid}/result.json"


def stock_result(args, iid: str) -> Path:
    return args.stock_out / iid.replace("/", "__") / "result.json"


INFRA = re.compile(r"usage limit|session limit|hit your|rate.?limit|can't reach the api|api error|overloaded|"
                   r"UsageLimitError|TransientError|connection|timed out", re.I)


def crfix_failed(path: Path) -> str | None:
    """Why a crfix result is not a real attempt (usage cap, API trouble, harness error), or None."""
    r = json.loads(path.read_text())
    if r.get("error") or r.get("incomplete"):
        return str(r.get("error") or "incomplete")[:200]
    for f in r.get("findings") or []:
        if f.get("error") and INFRA.search(str(f["error"])):
            return str(f["error"])[:200]
    return None


def stock_failed(path: Path, logfile: Path) -> str | None:
    """Why a stock-resolver result is not a real attempt, or None.

    The stock resolver gives no signal when Claude Code dies on a usage cap: it just sees no changes. A real
    "no changes" run exits 0 after a long answer; a capped one exits non-zero or prints almost nothing. A
    container that never started (missing image, bad mount) is recorded as 0 tests passed, so the log is checked."""
    r = json.loads(path.read_text())
    text = logfile.read_text() if logfile.exists() else ""
    if "Error processing instance" in text or r.get("error"):
        m = re.search(r"RuntimeError: (.+)", text)
        return (m.group(1) if m else str(r.get("error") or "error processing instance"))[:200]
    tests = r.get("results") or r.get("test_results") or []
    if any(t.get("error") == "Agent made no changes" for t in tests):
        m = list(re.finditer(r"Claude Code returned \(rc=(-?\d+), output=(\d+) chars\)", text))
        if not m or int(m[-1].group(1)) != 0 or int(m[-1].group(2)) < 200:
            return "agent produced no changes and exited abnormally (usage cap or API error?)"
    return None


def docker(*cmd: str) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *cmd], capture_output=True, text=True)


def refresh_credentials(path: Path) -> None:
    """Re-export the Claude login from the macOS Keychain to `path` (mode 600) for the stock resolver to mount.

    Claude Code keeps the Keychain entry fresh, but a file copy goes stale (access tokens last hours), and
    the container's Claude Code then fails on auth within seconds. If the stored token is about to expire,
    one tiny `claude -p` call refreshes it first. The token is never printed or logged."""
    def export() -> dict | None:
        r = subprocess.run(["security", "find-generic-password", "-s", "Claude Code-credentials", "-w"],
                           capture_output=True, text=True)
        if r.returncode:
            return None
        old = os.umask(0o077)
        try:
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(r.stdout)
            tmp.replace(path)
        finally:
            os.umask(old)
        try:
            return json.loads(r.stdout).get("claudeAiOauth") or {}
        except ValueError:
            return {}

    oauth = export()
    if oauth is None:
        return  # not macOS / no Keychain entry: use whatever file is there
    if (oauth.get("expiresAt") or 0) / 1000 - time.time() < 1800:
        subprocess.run(["claude", "-p", "ok", "--model", "claude-haiku-4-5", "--tools", "", "--setting-sources", ""],
                       capture_output=True, text=True, timeout=300, env={k: v for k, v in os.environ.items()
                                                                         if k != "ANTHROPIC_API_KEY"})
        export()


def prepare_image(iid: str) -> list[str]:
    """The stock resolver starts `reviewbench/<slug>:latest`, which is not the registry name. Pull the
    published image and tag it that way. Returns the tags to remove afterwards."""
    from run_trackb import image_for, pull

    image = image_for(iid)
    pull(image)
    local = f"reviewbench/{iid.split('@')[0].lower()}:latest"
    if image != local:
        docker("tag", image, local)
    return [local, image]


def drop_image(tags: list[str]) -> None:
    for t in tags:
        docker("rmi", "-f", t)


def run(cmd: list[str], cwd: Path, env: dict, logfile: Path, timeout: int) -> int:
    with logfile.open("w") as f:  # one attempt per log: failure checks must not see an earlier try's errors
        f.write(f"$ {' '.join(cmd)}\n")
        try:
            return subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            f.write("TIMEOUT\n")
            return 124


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ccrab", required=True, type=Path)
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--set", nargs="+", default=["sample10"])
    ap.add_argument("--cr-out", type=Path, default=Path.home() / "ccrab-work/cr_out")
    ap.add_argument("--work", type=Path, default=Path.home() / "ccrab-work")
    ap.add_argument("--stock-out", type=Path, default=Path.home() / "ccrab-work/stock_cr")
    ap.add_argument("--credentials", type=Path, default=Path.home() / ".claude/.credentials.json")
    ap.add_argument("--model", default="claude-sonnet-4-6")
    ap.add_argument("--no-stock", action="store_true")
    ap.add_argument("--no-crfix", action="store_true")
    ap.add_argument("--poll", type=int, default=120, help="seconds between looks for new reviews")
    ap.add_argument("--idle-hours", type=float, default=6)
    ap.add_argument("--max-tries", type=int, default=8, help="per instance per fixer, counting failed attempts")
    ap.add_argument("--retry-wait", type=int, default=900, help="wait after a failed attempt, seconds; doubles to 1 h")
    ap.add_argument("--timeout", type=int, default=7200, help="per instance per fixer, seconds")
    args = ap.parse_args()
    args.stock_out.mkdir(parents=True, exist_ok=True)

    ids = instance_ids(args.ccrab, args.set)
    stage4 = args.ccrab / "results_pipeline_funnel/stage4_agent_resolved.jsonl"
    testgen = args.data / "testgen_combined/testgen_combined"
    py_repo, py_ccrab = REPO / ".venv/bin/python", Path.home() / ".venvs/ccrab/bin/python"
    env = {**os.environ, "PYTHONPATH": str(REPO), "GITHUB_TOKEN": os.environ.get("GITHUB_TOKEN", "")}
    if not env["GITHUB_TOKEN"]:
        gh = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        env["GITHUB_TOKEN"] = gh.stdout.strip()
    env.pop("ANTHROPIC_API_KEY", None)
    logs = args.work / "cr_pipeline_logs"
    logs.mkdir(exist_ok=True)
    warned_creds = False
    idle_since = time.time()
    tries: dict[tuple[str, str], int] = {}
    not_before: dict[tuple[str, str], float] = {}  # a failed cell is retried after a growing wait

    def attempt(cell: str, iid: str, result: Path, cmd: list[str], cwd: Path, failed, setup=None, teardown=None) -> bool:
        """Run one cell if due; discard a failed result so it is retried later. True if it ran."""
        key = (cell, iid)
        if result.exists() or tries.get(key, 0) >= args.max_tries or time.time() < not_before.get(key, 0):
            return False
        tries[key] = tries.get(key, 0) + 1
        logfile = logs / f"{cell}-{iid}.log"
        log(f"{iid}: {cell} (try {tries[key]})")
        tags = []
        try:
            tags = setup() if setup else []
            if cell == "stock":
                refresh_credentials(args.credentials)
            rc = run(cmd, cwd, env, logfile, args.timeout)
        except Exception as e:  # noqa: BLE001 — e.g. image pull failed; retried like any failed attempt
            rc = 1
            logfile.write_text(f"Error processing instance\nRuntimeError: {type(e).__name__}: {e}\n")
        finally:
            if teardown:
                teardown(tags)
        why = failed(result, logfile) if result.exists() else f"no result (exit {rc})"
        if why:
            wait = min(args.retry_wait * 2 ** (tries[key] - 1), 3600)
            not_before[key] = time.time() + wait
            if result.exists():
                result.rename(result.with_name(f"failed-try{tries[key]}.json"))
            log(f"{iid}: {cell} failed: {why}; retry in {wait}s ({tries[key]}/{args.max_tries})")
        else:
            log(f"{iid}: {cell} done")
        return True

    while True:
        progressed = False
        pending = 0
        for iid in ids:
            try:
                if not reviewed(args.cr_out, iid):
                    pending += 1
                    continue
                count = n_findings(args.cr_out, iid)
                if count == 0:
                    continue  # nothing to fix
                if not args.no_crfix:
                    cmd = [str(py_repo), "validation/run_trackb.py", "--data", str(args.data), "--stage4", str(stage4),
                           "--work", str(args.work), "--backend", "claude-code", "--model", args.model,
                           "--reviews", "coderabbit", "--coderabbit-dir", str(args.cr_out), iid]
                    progressed |= attempt("crfix", iid, crfix_result(args, iid), cmd, REPO,
                                          lambda r, _l: crfix_failed(r))
                if not args.no_stock:
                    if not args.credentials.exists():
                        if not warned_creds:
                            log(f"stock resolver waiting: no credentials file at {args.credentials}")
                            warned_creds = True
                        continue
                    cmd = [str(py_ccrab), "run_tool_eval.py", "--instance-id", iid, "--tool", "coderabbit",
                           "--tool-results-dir", str(args.cr_out), "--testgen-dir", str(testgen),
                           "--stage3-file", str(args.ccrab / "results_pipeline_funnel/stage3_testgen_verified.jsonl"),
                           "--output-dir", str(args.stock_out), "--model", args.model,
                           "--credentials", str(args.credentials)]
                    progressed |= attempt("stock", iid, stock_result(args, iid), cmd, args.ccrab, stock_failed,
                                          setup=lambda i=iid: prepare_image(i), teardown=drop_image)
            except Exception as e:  # noqa: BLE001 — one bad instance must not stop the watcher
                log(f"{iid}: pipeline error {type(e).__name__}: {e}")
        if progressed:
            idle_since = time.time()
        waiting_on_stock = (not args.no_stock) and not args.credentials.exists() and any(
            reviewed(args.cr_out, i) and n_findings(args.cr_out, i) > 0 and not stock_result(args, i).exists() for i in ids)
        retrying = any(t > time.time() for t in not_before.values())
        if pending == 0 and not progressed and not waiting_on_stock and not retrying:
            log("all reviewed and fixed")
            return
        if time.time() - idle_since > args.idle_hours * 3600:
            log(f"nothing new for {args.idle_hours} h; stopping ({pending} unreviewed)")
            return
        time.sleep(args.poll)


if __name__ == "__main__":
    main()

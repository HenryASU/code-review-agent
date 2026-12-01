"""Collect CodeRabbit reviews for c-CRAB instances, unattended and restartable.

Runs c-CRAB's `run_batch_baselines.py --tools coderabbit` one instance at a time, then fixes up the result:
c-CRAB's parser finds nothing in CodeRabbit CLI 0.9.x output, so the findings are re-parsed from the raw
`coderabbit.txt` (see run_trackb.parse_coderabbit_plain) and written back into `result.json`, which is what
c-CRAB's stock resolver (`run_batch_tool_eval.py --tool coderabbit`) and `run_trackb.py --reviews coderabbit` read.

A review counts as done only when the CLI printed "Review complete". Anything else (rate limit, auth, network)
is waited out with a growing delay and retried; an instance that keeps failing is skipped and retried on the
next pass. Finished instances are skipped on restart. Uses no Claude usage.

Usage:
  python validation/collect_coderabbit.py --ccrab ~/ccrab-work/ccrab [--set sample10|all|IDS...] [--out DIR]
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
from run_trackb import parse_coderabbit_plain  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
SAMPLE10 = REPO / "validation/results/trackb/sample10.json"


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def instance_ids(ccrab: Path, which: list[str]) -> list[str]:
    """`sample10` and `all` expand to instance lists; anything else is an instance ID. Order is kept."""
    out: list[str] = []
    for w in which:
        if w == "sample10":
            out += json.loads(SAMPLE10.read_text())["instances"]
        elif w == "all":
            stage4 = ccrab / "results_pipeline_funnel/stage4_agent_resolved.jsonl"
            out += sorted(json.loads(l)["instance_id"] for l in stage4.read_text().split("\n") if l.strip())
        else:
            out.append(w)
    return list(dict.fromkeys(out))


def told_to_wait(text: str) -> int | None:
    """Seconds CodeRabbit says to wait ("You can wait 45 minutes for the limit to reset"), else None."""
    m = re.search(r"wait\s+(?:about\s+|another\s+)?(\d+)\s*(second|minute|min|hour|hr)s?", " ".join(text.split()), re.I)
    if not m:
        return None
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)[0].lower()]


def reviewed(out: Path, iid: str) -> bool:
    raw = out / iid.replace("/", "__") / "coderabbit.txt"
    return raw.exists() and "Review complete" in raw.read_text()


def fix_up(out: Path, iid: str) -> int:
    """Write findings parsed from the raw output into result.json; returns how many."""
    d = out / iid.replace("/", "__")
    res = json.loads((d / "result.json").read_text())
    tool = res.setdefault("tools", {}).setdefault("coderabbit", {})
    findings = parse_coderabbit_plain((d / "coderabbit.txt").read_text())
    tool.update(findings=findings, num_findings=len(findings), success=True, findings_parsed_by="crfix")
    (d / "result.json").write_text(json.dumps(res, indent=2))
    return len(findings)


def review_one(args, iid: str) -> bool:
    ids_file = args.out / ".one.txt"
    ids_file.write_text(iid + "\n")
    env = {**os.environ, "HF_HOME": str(args.hf_home), "PATH": f"{Path.home()}/.local/bin:{os.environ['PATH']}"}
    cmd = [str(args.ccrab_python), "run_batch_baselines.py", "--split", "test", "--tools", "coderabbit",
           "--instances-file", str(ids_file), "--output-dir", str(args.out), "--repos-dir", str(args.repos),
           "--timeout", str(args.timeout), "--keep-repos", "--no-resume"]
    try:
        subprocess.run(cmd, cwd=args.ccrab, env=env, capture_output=True, text=True, timeout=args.timeout + 900)
    except subprocess.TimeoutExpired:
        log(f"{iid}: hung past the timeout")
        return False
    return reviewed(args.out, iid)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ccrab", required=True, type=Path, help="c-CRAB checkout (has run_batch_baselines.py)")
    ap.add_argument("--set", nargs="+", default=["sample10"], help="sample10, all, or instance IDs")
    ap.add_argument("--out", type=Path, default=Path.home() / "ccrab-work/cr_out")
    ap.add_argument("--repos", type=Path, default=Path.home() / "ccrab-work/repos")
    ap.add_argument("--hf-home", type=Path, default=Path.home() / "ccrab-work/hf")
    ap.add_argument("--ccrab-python", type=Path, default=Path.home() / ".venvs/ccrab/bin/python")
    ap.add_argument("--timeout", type=int, default=900, help="per review, seconds")
    ap.add_argument("--wait", type=int, default=600, help="first wait after a failed review, seconds; doubles up to 1 h")
    ap.add_argument("--attempts", type=int, default=4, help="per instance per pass")
    ap.add_argument("--max-limit-waits", type=int, default=12, help="timed rate-limit waits per instance per pass")
    ap.add_argument("--passes", type=int, default=6, help="rounds over instances that still failed")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    args.repos.mkdir(parents=True, exist_ok=True)

    ids = instance_ids(args.ccrab, args.set)
    for n in range(1, args.passes + 1):
        for i in ids:
            if reviewed(args.out, i):
                fix_up(args.out, i)  # idempotent; covers reviews made by hand
        todo = [i for i in ids if not reviewed(args.out, i)]
        log(f"pass {n}: {len(todo)} of {len(ids)} instances to review")
        if not todo:
            break
        for iid in todo:
            wait, attempt, rate_limited = args.wait, 0, 0
            while attempt < args.attempts and rate_limited < args.max_limit_waits:
                t0 = time.time()
                if review_one(args, iid):
                    log(f"{iid}: reviewed, {fix_up(args.out, iid)} findings ({time.time() - t0:.0f}s)")
                    break
                raw = args.out / iid.replace("/", "__") / "coderabbit.txt"
                text = raw.read_text() if raw.exists() else ""
                log(f"{iid}: failed: {' '.join(text[-300:].split()) or '(no output)'}")
                said = told_to_wait(text)
                if said is not None:
                    # A rate limit that CodeRabbit gave a time for: wait exactly that, and it is not a failed attempt.
                    rate_limited += 1
                    log(f"rate limited; waiting {said + 60}s (as CodeRabbit asked)")
                    time.sleep(said + 60)
                else:
                    attempt += 1
                    if attempt < args.attempts:
                        log(f"waiting {wait}s")
                        time.sleep(wait)
                        wait = min(wait * 2, 3600)
    done = [i for i in ids if reviewed(args.out, i)]
    counts = {i: len(json.loads((args.out / i / "result.json").read_text())["tools"]["coderabbit"]["findings"]) for i in done}
    log(f"done: {len(done)}/{len(ids)} reviewed; findings per instance: {counts}")
    missing = [i for i in ids if i not in done]
    if missing:
        log("still missing: " + ", ".join(missing))


if __name__ == "__main__":
    main()

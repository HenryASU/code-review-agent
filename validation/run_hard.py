"""Track B on the 155 cases c-CRAB dropped because the stock resolver failed them (the "hard" cases).

They have verified hidden tests (Stage 3) and stock-resolver results (`agent_resolution_combined`,
claude-sonnet-4-6 on the human reviews: 0 of 155 resolved), but no published Docker image and almost no
Claude Code reviews. So for each case, in turn:

  build the image with c-CRAB's own builder (`execution.build_swe_care`, run from a c-CRAB checkout)
  -> run_trackb.py with --reviews human on that image -> delete the image and build cache

One case at a time keeps disk use to a single image. Cases that already have a result are skipped, so the
script can be stopped and restarted. Stops when free disk falls below --min-free-gb.

Usage:
  python validation/run_hard.py --ccrab CCRAB_CHECKOUT --ccrab-python PY --data CCRAB_DATA --work WORKDIR \
      [--model claude-sonnet-4-6] [--backend claude-code] [--limit N] [INSTANCE_ID ...]

CCRAB_DATA is the same unzipped layout run_trackb.py takes. PY is a Python with `datasets` installed.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
# How Claude Code reports a subscription usage cap; a result with these errors is retried after a wait.
LIMIT_MARKERS = ("usage limit", "hit your limit", "rate_limit", "rate limit", "overloaded")
OUT = HERE / "results" / "trackb"


def free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1e9


def hard_ids(funnel: Path) -> list[str]:
    def ids(name):
        return [json.loads(l)["instance_id"] for l in (funnel / name).read_text().split("\n") if l.strip()]

    final = set(ids("stage4_agent_resolved.jsonl"))
    return [i for i in ids("stage3_testgen_verified.jsonl") if i not in final]


def build(iid: str, rec: dict, args, log) -> bool:
    commit = rec["commit_to_review"]["head_commit"][:7]
    selector = f"{rec['repo'].replace('/', '__')}__{commit}"
    dataset = Path(args.work) / "hardset"
    dataset.mkdir(parents=True, exist_ok=True)
    (dataset / "test.jsonl").write_text(json.dumps(rec) + "\n")
    cmd = [args.ccrab_python, "-m", "execution.build_swe_care", "--dataset", str(dataset), "--split", "test",
           "--instance", selector, "--max-workers", "1", "--build-timeout-sec", str(args.build_timeout),
           "--cache-dir", f"{args.work}/cache", "--repos-dir", f"{args.work}/repos",
           "--context-root", f"{args.work}/contexts", "--output-dir", f"{args.work}/build-out",
           "--apt-proxy", "", "--pip-index-url", "https://pypi.org/simple"]
    with open(Path(args.work) / "build_logs" / f"{iid}.log", "w") as f:
        r = subprocess.run(cmd, cwd=args.ccrab, stdout=f, stderr=subprocess.STDOUT,
                           env={**__import__("os").environ, "HF_HUB_OFFLINE": "1"})
    built = subprocess.run(["docker", "images", "-q", f"reviewbench/{iid.split('@')[0].lower()}"],
                           capture_output=True, text=True).stdout.strip()
    log(f"build {'ok' if built else 'FAILED'} (exit {r.returncode})")
    return bool(built)


def hit_limit(result_file: Path) -> bool:
    if not result_file.exists():
        return False
    text = result_file.read_text().lower()
    return any(m in text for m in LIMIT_MARKERS)


def cleanup(iid: str) -> None:
    subprocess.run(["docker", "rmi", "-f", f"reviewbench/{iid.split('@')[0].lower()}:latest"], capture_output=True)
    subprocess.run(["docker", "builder", "prune", "-af"], capture_output=True)
    subprocess.run(["docker", "image", "prune", "-f"], capture_output=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("instances", nargs="*", help="default: all hard cases")
    ap.add_argument("--ccrab", required=True, type=Path)
    ap.add_argument("--ccrab-python", required=True)
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--work", required=True)
    ap.add_argument("--model", default="claude-sonnet-4-6")
    ap.add_argument("--backend", default="claude-code")
    ap.add_argument("--max-turns", type=int, default=20)
    ap.add_argument("--budget-usd", type=float, default=1000.0, help="list-price-equivalent cap for run_trackb")
    ap.add_argument("--tag", default="hard")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--build-timeout", type=int, default=3600)
    ap.add_argument("--min-free-gb", type=float, default=10.0)
    ap.add_argument("--limit-wait-min", type=float, default=30.0, help="wait after hitting the usage cap")
    args = ap.parse_args()

    funnel = args.ccrab / "results_pipeline_funnel"
    recs = {json.loads(l)["instance_id"]: json.loads(l)
            for l in (funnel / "stage3_testgen_verified.jsonl").read_text().split("\n") if l.strip()}
    todo = args.instances or hard_ids(funnel)
    if args.limit:
        todo = todo[: args.limit]
    (Path(args.work) / "build_logs").mkdir(parents=True, exist_ok=True)
    name = args.model if args.backend == "api" else f"{args.model}-claude-code"
    results = OUT / f"{name}-{args.tag}"

    for n, iid in enumerate(todo, 1):
        def log(msg, iid=iid, n=n):
            print(f"[hard {n}/{len(todo)}] {iid}: {msg}", file=sys.stderr, flush=True)

        if (results / iid / "result.json").exists():
            log("done already")
            continue
        if free_gb(Path(args.work)) < args.min_free_gb:
            log(f"stopping: {free_gb(Path(args.work)):.1f} GB free < {args.min_free_gb}")
            break
        t0 = time.time()
        try:
            if not build(iid, recs[iid], args, log):
                (results / iid).mkdir(parents=True, exist_ok=True)
                (results / iid / "build_failed.json").write_text(json.dumps({"instance_id": iid, "error": "image build failed"}))
                continue
            common = [sys.executable, str(HERE / "run_trackb.py"), "--data", str(args.data),
                      "--stage4", str(funnel / "stage3_testgen_verified.jsonl"), "--work", args.work,
                      "--reviews", "human", "--tag", args.tag, "--keep-images"]
            # Gold first: the merged fix must pass the hidden tests, or this locally built image is not usable.
            r = subprocess.run([*common, "--replay-gold", iid], stderr=subprocess.PIPE, text=True)
            log("gold " + (r.stderr.strip().splitlines() or ["(no output)"])[-1])
            for _ in range(12):
                r = subprocess.run([*common, "--backend", args.backend, "--model", args.model,
                                    "--max-turns", str(args.max_turns), "--budget-usd", str(args.budget_usd), iid],
                                   stderr=subprocess.PIPE, text=True)
                log((r.stderr.strip().splitlines() or ["(no output)"])[-1])
                if not hit_limit(results / iid / "result.json"):
                    break
                # A capped run scores zero for reasons that have nothing to do with crfix: discard and retry.
                shutil.rmtree(results / iid, ignore_errors=True)
                log(f"usage cap hit; waiting {args.limit_wait_min:.0f} min")
                time.sleep(args.limit_wait_min * 60)
        finally:
            cleanup(iid)
            log(f"{(time.time() - t0) / 60:.1f} min, {free_gb(Path(args.work)):.1f} GB free")


if __name__ == "__main__":
    main()

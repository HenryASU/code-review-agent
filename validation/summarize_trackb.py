"""Summarize Track B: crfix vs the published stock resolver on the same Claude Code reviews.

Usage: python validation/summarize_trackb.py [--model claude-sonnet-4-6]
Writes validation/results/trackb/summary.json and summary.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).parent / "results" / "trackb"
PRICES = {"claude-sonnet-4-6": (3.0, 15.0), "claude-opus-5": (5.0, 25.0)}


def cost(usage: dict | None, model: str) -> float:
    """Cache writes cost 1.25x input, cache reads 0.1x input."""
    u, (p_in, p_out) = usage or {}, PRICES[model]
    return (u.get("input_tokens", 0) * p_in + u.get("cache_creation_input_tokens", 0) * p_in * 1.25
            + u.get("cache_read_input_tokens", 0) * p_in * 0.1 + u.get("output_tokens", 0) * p_out) / 1e6


def _gave_up(finding: dict) -> bool:
    """The fix loop ended without an accepted plan: 30 turns used, or the model stopped without submitting."""
    err = finding.get("error") or ""
    return "no accepted submit_fix_plan" in err or "without calling submit_fix_plan" in err


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="claude-sonnet-4-6")
    ap.add_argument("--tag", default="", help="results folder suffix used by run_trackb.py --tag")
    ap.add_argument("--subset", default="subset20.json", help="file in results/trackb listing the instances")
    args = ap.parse_args()
    run = f"{args.model}-{args.tag}" if args.tag else args.model
    subset_info = json.loads((ROOT / args.subset).read_text())
    subset = subset_info["instances"]
    first_group = set(subset_info.get("step3", subset[:10]))
    rows, spend = [], 0.0
    for f in sorted((ROOT / run).glob("*/*.json")):
        spend += cost(json.loads(f.read_text()).get("usage"), args.model)
    for iid in subset:
        d = ROOT / run / iid
        res = d / "result.json"
        replay = ROOT / "replay" / iid / "result.json"
        row = {"instance_id": iid, "group": "step3" if iid in first_group else "random"}
        if replay.exists():
            rp = json.loads(replay.read_text())
            row["replay_matches_published"] = rp["num_tests_passed"] == rp["published_baseline"]["num_tests_passed"]
        if not res.exists():
            row["status"] = "incomplete (budget)" if (d / "partial.json").exists() else "not run"
            rows.append(row)
            continue
        r = json.loads(res.read_text())
        pb = r["published_baseline"]
        f = r.get("findings") or []
        row.update(
            status="error" if r.get("error") else "done",
            tests=r["num_tests"], crfix_passed=r["num_tests_passed"], stock_passed=pb["num_tests_passed"],
            crfix_rate=r["test_pass_rate"], stock_rate=pb["test_pass_rate"],
            findings=len(f),
            findings_fixed=sum(1 for x in f if x.get("written")),
            findings_no_change=sum(1 for x in f if x.get("no_change")),
            findings_gave_up=sum(1 for x in f if _gave_up(x)),
            findings_other_error=sum(1 for x in f if x.get("error") and not _gave_up(x)),
            cost_usd=round(cost(r.get("usage"), args.model), 2),
            minutes=round(r.get("seconds", 0) / 60, 1),
            error=r.get("error"),
        )
        rows.append(row)

    done = [r for r in rows if r.get("status") == "done"]
    agg = {
        "model": args.model,
        "instances_planned": len(subset),
        "instances_done": len(done),
        "tests": sum(r["tests"] for r in done),
        "crfix_tests_passed": sum(r["crfix_passed"] for r in done),
        "stock_tests_passed": sum(r["stock_passed"] for r in done),
        "crfix_mean_instance_rate": sum(r["crfix_rate"] for r in done) / len(done) if done else 0,
        "stock_mean_instance_rate": sum(r["stock_rate"] for r in done) / len(done) if done else 0,
        "crfix_better": [r["instance_id"] for r in done if r["crfix_passed"] > r["stock_passed"]],
        "stock_better": [r["instance_id"] for r in done if r["crfix_passed"] < r["stock_passed"]],
        "findings": sum(r["findings"] for r in done),
        "findings_fixed": sum(r["findings_fixed"] for r in done),
        "findings_no_change": sum(r["findings_no_change"] for r in done),
        "findings_gave_up": sum(r["findings_gave_up"] for r in done),
        "findings_other_error": sum(r["findings_other_error"] for r in done),
        "recorded_spend_usd": round(spend, 2),
        "replay_parity": f"{sum(1 for r in rows if r.get('replay_matches_published'))}/"
                         f"{sum(1 for r in rows if 'replay_matches_published' in r)}",
    }
    suffix = (f"_{args.tag}" if args.tag else "") + ("" if args.subset == "subset20.json" else "_" + Path(args.subset).stem)
    (ROOT / f"summary{suffix}.json").write_text(json.dumps({"aggregate": agg, "rows": rows}, indent=2))

    lines = ["# Track B summary", "", "```json", json.dumps(agg, indent=2), "```", "",
             "| Instance | Status | Tests | crfix | stock | Findings (fixed / no change / gave up) | Cost | Min |",
             "|---|---|---:|---:|---:|---|---:|---:|"]
    for r in rows:
        if r.get("status") != "done":
            lines.append(f"| `{r['instance_id']}` | {r['status']} | | | | | | |")
            continue
        lines.append(f"| `{r['instance_id']}` | done | {r['tests']} | {r['crfix_passed']} | {r['stock_passed']} | "
                     f"{r['findings']} ({r['findings_fixed']} / {r['findings_no_change']} / {r['findings_gave_up']}) | "
                     f"${r['cost_usd']:.2f} | {r['minutes']} |")
    (ROOT / f"summary{suffix}.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(agg, indent=2))


if __name__ == "__main__":
    main()

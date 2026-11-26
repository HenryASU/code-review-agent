"""crfix vs the published stock resolver, on all scored tests and on the paper's 234 validated tests.

c-CRAB's released per-instance scores count every Stage-3 test of the 184 final instances (458 tests); the
paper reports 234, the tests whose comment survived its validation stage. Both are reported here. For the
stock resolver, per-test results come from the published `results_eval_claude-code`; a test is "validated"
when its comment text matches a comment in the Stage-4 record (same rule as run_trackb.validated_indices).

Usage:
  python validation/summarize_full.py --data DATA_DIR --stage4 STAGE4_JSONL [--run claude-sonnet-4-6-claude-code-full]
Writes validation/results/trackb/<run>/summary.md and summary.json.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).parent / "results" / "trackb"


def norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def truthy(v) -> bool:
    return v is True or str(v).lower() == "true"


def stock_scores(published: Path, kept: set[str]) -> tuple[int, int, int, int]:
    """(passed, total, validated passed, validated total) for the published stock run."""
    if not published.exists():
        return 0, 0, 0, 0
    tests = json.loads(published.read_text()).get("results") or []
    val = [t for t in tests if norm(t.get("comment_text")) in kept]
    return (sum(truthy(t.get("test_passed")) for t in tests), len(tests),
            sum(truthy(t.get("test_passed")) for t in val), len(val))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--stage4", required=True, type=Path)
    ap.add_argument("--run", default="claude-sonnet-4-6-claude-code-full", help="folder under results/trackb")
    args = ap.parse_args()

    recs = {json.loads(l)["instance_id"]: json.loads(l) for l in args.stage4.read_text().split("\n") if l.strip()}
    run = ROOT / args.run
    rows = []
    for iid in sorted(recs):
        res = run / iid / "result.json"
        if not res.exists():
            continue
        r = json.loads(res.read_text())
        kept = {norm(c.get("text")) for c in recs[iid].get("reference_review_comments") or []}
        published = args.data / "results_eval_claude-code/results_eval_claude-code" / iid / "result.json"
        sp, st, svp, svt = stock_scores(published, kept)
        findings = r.get("findings") or []
        rows.append({
            "instance_id": iid,
            "crfix": r.get("num_tests_passed", 0), "tests": r.get("num_tests", 0),
            "crfix_validated": r.get("num_validated_tests_passed", 0), "validated_tests": r.get("num_validated_tests", 0),
            "stock": sp, "stock_tests": st, "stock_validated": svp, "stock_validated_tests": svt,
            "findings": len(findings),
            "fixed": sum(bool(f.get("accepted")) and not f.get("no_change") for f in findings),
            "no_change": sum(bool(f.get("no_change")) for f in findings),
            "skipped": sum(bool(f.get("skipped")) for f in findings),
            "errors": sum(bool(f.get("error")) for f in findings),
            "history_threads": (r.get("config") or {}).get("history_threads"),
            "error": r.get("error"),
        })

    def total(key: str) -> int:
        return sum(x[key] for x in rows)

    def wins(a: str, b: str) -> int:
        return sum(x[a] > x[b] for x in rows)

    summary = {
        "run": args.run, "instances_done": len(rows), "instances_total": len(recs),
        "all_tests": {"tests": total("tests"), "crfix": total("crfix"), "stock": total("stock"),
                      "crfix_better": wins("crfix", "stock"), "stock_better": wins("stock", "crfix")},
        "validated_tests": {"tests": total("validated_tests"), "crfix": total("crfix_validated"),
                            "stock": total("stock_validated"),
                            "crfix_better": wins("crfix_validated", "stock_validated"),
                            "stock_better": wins("stock_validated", "crfix_validated")},
        "findings": {k: total(k) for k in ("findings", "fixed", "no_change", "skipped", "errors")},
        "harness_errors": [x["instance_id"] for x in rows if x["error"]],
    }
    (run / "summary.json").write_text(json.dumps({"summary": summary, "rows": rows}, indent=2))

    a, v = summary["all_tests"], summary["validated_tests"]
    lines = [
        f"# Track B: crfix vs stock — `{args.run}`", "",
        f"{len(rows)} of {len(recs)} instances done. Stock = published c-CRAB run (Claude Code + claude-sonnet-4-6).", "",
        "| Tests | n | crfix passed | stock passed | crfix better | stock better |",
        "|---|---:|---:|---:|---:|---:|",
        f"| All scored (released harness) | {a['tests']} | {a['crfix']} | {a['stock']} | {a['crfix_better']} | {a['stock_better']} |",
        f"| Validated (paper's 234) | {v['tests']} | {v['crfix']} | {v['stock']} | {v['crfix_better']} | {v['stock_better']} |",
        "", "Findings: " + ", ".join(f"{k} {n}" for k, n in summary["findings"].items()), "",
        "| Instance | crfix | stock | crfix (validated) | stock (validated) | findings fixed / total | history threads |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for x in rows:
        lines.append(f"| `{x['instance_id']}` | {x['crfix']}/{x['tests']} | {x['stock']}/{x['stock_tests']} | "
                     f"{x['crfix_validated']}/{x['validated_tests']} | {x['stock_validated']}/{x['stock_validated_tests']} | "
                     f"{x['fixed']}/{x['findings']} | {x['history_threads']} |")
    if summary["harness_errors"]:
        lines += ["", "Harness errors (not crfix failures; rerun these): " + ", ".join(summary["harness_errors"])]
    (run / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:8]))


if __name__ == "__main__":
    main()

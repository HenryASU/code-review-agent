"""Re-score saved Track B runs on the paper's 234 validated tests. No API calls, no Docker.

Earlier runs (claude-sonnet-4-6, -v2, -final, -final-nomap) saved per-test results but predate the
validated split. This applies the same rule as run_trackb.validated_indices to them, and compares with the
published stock resolver on the same tests.

Usage:
  python validation/rescore_validated.py --data CCRAB_DATA --stage4 STAGE4_JSONL \
      --run claude-sonnet-4-6-final [--subset heldout20.json ...]
"""

from __future__ import annotations

import argparse
import json
import re
from math import comb
from pathlib import Path

ROOT = Path(__file__).parent / "results" / "trackb"


def norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def truthy(v) -> bool:
    return v is True or str(v).lower() == "true"


def sign_p(wins: int, losses: int) -> float:
    """Two-sided exact sign test on cases where the two sides differ."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n)


def validated_indices(tests_path: Path, kept: set[str]) -> set[int]:
    results = json.loads(tests_path.read_text()).get("results", [])
    return {i for i, e in enumerate(results) if norm(e.get("comment_text")) in kept}


def stock_validated(published: Path, kept: set[str]) -> tuple[int, int]:
    tests = json.loads(published.read_text()).get("results") or []
    val = [t for t in tests if norm(t.get("comment_text")) in kept]
    return sum(truthy(t.get("test_passed")) for t in val), len(val)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--stage4", required=True, type=Path)
    ap.add_argument("--run", help="folder under results/trackb; omit to score only the published stock run")
    ap.add_argument("--subset", action="append", default=[], help="instance list file(s) in results/trackb")
    args = ap.parse_args()

    recs = {json.loads(l)["instance_id"]: json.loads(l) for l in args.stage4.read_text().split("\n") if l.strip()}
    pub = args.data / "results_eval_claude-code/results_eval_claude-code"
    tests_root = args.data / "testgen_combined/testgen_combined"

    if not args.run:  # sanity check: the published stock run on all 184 should give the paper's 75/234
        p = t = 0
        for iid, rec in recs.items():
            kept = {norm(c.get("text")) for c in rec.get("reference_review_comments") or []}
            f = pub / iid / "result.json"
            if f.exists():
                a, b = stock_validated(f, kept)
                p, t = p + a, t + b
        print(json.dumps({"stock_validated": f"{p}/{t}", "instances": len(recs)}))
        return

    ids = [i for s in args.subset for i in json.loads((ROOT / s).read_text())["instances"]] or sorted(recs)
    rows = []
    for iid in ids:
        res = ROOT / args.run / iid / "result.json"
        if not res.exists() or iid not in recs:
            continue
        r = json.loads(res.read_text())
        kept = {norm(c.get("text")) for c in recs[iid].get("reference_review_comments") or []}
        val = validated_indices(tests_root / iid / "result.json", kept)
        mine = [t for t in r.get("test_results") or [] if t.get("comment_index") in val]
        sp, st = stock_validated(pub / iid / "result.json", kept)
        rows.append({"instance_id": iid, "tests": len(mine), "crfix": sum(bool(t.get("test_passed")) for t in mine),
                     "stock": sp, "stock_tests": st})
    assert all(r["tests"] == r["stock_tests"] for r in rows), "validated test sets differ between crfix and stock"
    tot = lambda k: sum(r[k] for r in rows)  # noqa: E731
    w = [r["instance_id"] for r in rows if r["crfix"] > r["stock"]]
    l = [r["instance_id"] for r in rows if r["crfix"] < r["stock"]]
    print(json.dumps({"run": args.run, "subsets": args.subset, "instances": len(rows), "validated_tests": tot("tests"),
                      "crfix": tot("crfix"), "stock": tot("stock"), "crfix_better": w, "stock_better": l,
                      "same": len(rows) - len(w) - len(l), "sign_test_p": round(sign_p(len(w), len(l)), 2)}, indent=1))


if __name__ == "__main__":
    main()

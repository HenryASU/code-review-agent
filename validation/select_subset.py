"""Step 3: choose the 8-10 instance validation subset from c-CRAB Stage 4.

Deterministic, so the choice can be re-derived. Criteria, in order:
  1. a prebuilt image whose manifest resolved in Step 1 (status 200);
  2. exactly one reference review comment that is anchored to a .py file, so each
     instance is one comment -> one fix and maps directly onto crfix's input;
  3. a small patch under review (fewer changed lines first) and a small image;
  4. at most one instance per repository, for spread.

Usage:
    .venv/bin/python validation/select_subset.py <stage4_agent_resolved.jsonl> \
        validation/results/step1_image_manifest.jsonl [N] > validation/results/step3_subset.json
"""
from __future__ import annotations

import json
import sys


def changed_lines(patch: str) -> int:
    return sum(1 for l in patch.splitlines()
               if l[:1] in "+-" and not l.startswith(("+++", "---")))


def main(stage4: str, manifest: str, n: int = 10) -> None:
    images = {r["instance_id"]: r for r in map(json.loads, open(manifest)) if r["status"] == 200}
    candidates = []
    for row in map(json.loads, open(stage4)):
        iid = row["instance_id"]
        comments = row["reference_review_comments"]
        if iid not in images or len(comments) != 1 or not comments[0]["path"].endswith(".py"):
            continue
        c = comments[0]
        candidates.append({
            "instance_id": iid,
            "repo": row["repo"],
            "patch_changed_lines": changed_lines(row["commit_to_review"]["patch_to_review"]),
            "image": images[iid]["image"],
            "image_compressed_mb": images[iid]["compressed_mb"],
            "difficulty": row.get("metadata", {}).get("difficulty"),
            "comment_path": c["path"],
            "comment_line": c.get("line") or c.get("original_line"),
            "comment_text": c["text"],
        })
    candidates.sort(key=lambda c: (c["patch_changed_lines"], c["image_compressed_mb"]))
    chosen, seen = [], set()
    for c in candidates:
        if c["repo"] in seen:
            continue
        seen.add(c["repo"])
        chosen.append(c)
        if len(chosen) == n:
            break
    json.dump({"eligible": len(candidates), "criteria": __doc__.split("Usage")[0].strip(),
               "instances": chosen}, sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 10)

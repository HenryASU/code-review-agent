"""Step 4 prep: run crfix's grounding (no model calls) on the real repos of the validation subset.

For each instance in step3_subset.json:
  1. fetch the reviewed commit (commit_to_review.head_commit) of the upstream repo, depth 1;
  2. locate the review comment's anchor line in that checkout — c-CRAB only records `original_line`,
     which refers to the commit the reviewer saw, so we confirm it against the comment's diff_hunk
     and search for the hunk's last line when it does not match;
  3. run `JediIndex.context_for` and history-free retrieval, exactly as `crfix context` would.

Only static analysis runs over the checked-out code; nothing from those repositories is executed.

Usage:
    .venv/bin/python validation/ground_subset.py <stage4_agent_resolved.jsonl> validation/results/step3_subset.json \
        <checkout dir outside this repo> > validation/results/step4prep_grounding.jsonl
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from crfix.repomap import JediIndex
from crfix.repomap.base import EXTERNAL


def fetch(repo: str, sha: str, dest: Path) -> None:
    if (dest / ".git").exists() and _git(dest, "rev-parse", "HEAD").strip() == sha:
        return
    dest.mkdir(parents=True, exist_ok=True)
    _git(dest, "init", "-q")
    _git(dest, "fetch", "-q", "--depth", "1", f"https://github.com/{repo}.git", sha)
    _git(dest, "checkout", "-q", "FETCH_HEAD")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def hunk_anchor(diff_hunk: str) -> str | None:
    """The last line of a GitHub diff_hunk is the line the comment is attached to."""
    for line in reversed(diff_hunk.splitlines()):
        if line.startswith("@@"):
            return None
        if line[:1] in "+ ":
            return line[1:]
        # a "-" line means the comment sits on a removed line, which no longer exists in the new file
        if line.startswith("-"):
            return None
    return None


def locate(lines: list[str], recorded: int | None, anchor: str | None) -> tuple[int | None, str]:
    """Return (line, how) for the comment's anchor in the checked-out file."""
    if recorded and anchor is not None and 1 <= recorded <= len(lines) and lines[recorded - 1] == anchor:
        return recorded, "recorded line matches hunk"
    if anchor is not None and anchor.strip():
        hits = [i for i, l in enumerate(lines, 1) if l == anchor]
        if len(hits) == 1:
            return hits[0], f"recorded line {recorded} off; unique hunk match"
        if hits:
            best = min(hits, key=lambda i: abs(i - (recorded or 0)))
            return best, f"recorded line {recorded} off; {len(hits)} hunk matches, nearest taken"
    if recorded and 1 <= recorded <= len(lines):
        return recorded, "hunk anchor not found; recorded line used unverified"
    return None, f"cannot place comment (recorded line {recorded}, file has {len(lines)} lines)"


def main(stage4: str, subset: str, checkout_root: str) -> None:
    rows = {r["instance_id"]: r for r in map(json.loads, open(stage4))}
    root = Path(checkout_root)
    for inst in json.load(open(subset))["instances"]:
        iid = inst["instance_id"]
        row = rows[iid]
        c = row["reference_review_comments"][0]
        sha = row["commit_to_review"]["head_commit"]
        out = {"instance_id": iid, "repo": row["repo"], "commit": sha, "file": c["path"],
               "comment": c["text"]}
        dest = root / iid.split("@")[0]
        try:
            t0 = time.time()
            fetch(row["repo"], sha, dest)
            out["fetch_s"] = round(time.time() - t0, 1)
            path = dest / c["path"]
            if not path.exists():
                out["error"] = "commented file absent at reviewed commit"
                print(json.dumps(out), flush=True)
                continue
            lines = path.read_text(errors="replace").splitlines()
            recorded = c.get("line") or c.get("original_line")
            recorded = int(recorded) if recorded not in (None, "None") else None
            line, how = locate(lines, recorded, hunk_anchor(c.get("diff_hunk") or ""))
            out.update(recorded_line=recorded, line=line, placement=how)
            if line is None:
                print(json.dumps(out), flush=True)
                continue
            t0 = time.time()
            ctx = JediIndex(dest).context_for(c["path"], line)
            out["ground_s"] = round(time.time() - t0, 1)
            out["context"] = json.loads(ctx.model_dump_json())
            out["summary"] = {"symbols": len(ctx.symbols), "definitions": len(ctx.definitions),
                              "references": len(ctx.references),
                              "external_symbols": sum(1 for s in ctx.symbols if s.file == EXTERNAL)}
        except Exception as e:  # record and move on: one bad instance must not hide the others
            out["error"] = f"{type(e).__name__}: {e}"[:500]
        print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])

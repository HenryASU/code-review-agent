"""What the Track B harness hands crfix besides the comment: PR context, the commented hunk, resolved paths."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))

from run_trackb import coderabbit_findings, parse_coderabbit_plain, hunk_for, pr_context, resolve_path  # noqa: E402

from crfix import prompts  # noqa: E402
from crfix.models import ReviewComment  # noqa: E402

PATCH = """\
diff --git a/pkg/a.py b/pkg/a.py
index 1..2 100644
--- a/pkg/a.py
+++ b/pkg/a.py
@@ -1,3 +1,4 @@
 import os
+import json
 x = 1
 y = 2
@@ -20,2 +21,3 @@ def f():
     return x
+    # tail
diff --git a/docs/b.md b/docs/b.md
--- a/docs/b.md
+++ b/docs/b.md
@@ -1 +1 @@
-old
+new
"""
REC = {"title": "Parse payloads as JSON", "body": "Fixes #12.", "commit_to_review": {"patch_to_review": PATCH}}


def test_pr_context_carries_title_files_and_only_the_commented_files_diff():
    pr = pr_context(REC, "pkg/a.py")
    assert pr.title == "Parse payloads as JSON" and pr.changed_files == ["pkg/a.py", "docs/b.md"]
    assert "+import json" in pr.file_patch and "docs/b.md" not in pr.file_patch
    assert pr_context(REC, "other.py").file_patch is None


def test_hunk_for_picks_the_hunk_containing_the_new_side_line():
    patch = pr_context(REC, "pkg/a.py").file_patch
    assert hunk_for(patch, 2).startswith("@@ -1,3 +1,4 @@")
    assert hunk_for(patch, 22).startswith("@@ -20,2 +21,3 @@")
    assert hunk_for(patch, 10) is None


def test_bare_file_names_resolve_only_when_unambiguous(tmp_path):
    (tmp_path / "lib/x").mkdir(parents=True)
    (tmp_path / "lib/x/ssh.py").write_text("")
    (tmp_path / "a").mkdir()
    (tmp_path / "a/util.py").write_text("")
    (tmp_path / "b").mkdir()
    (tmp_path / "b/util.py").write_text("")
    assert resolve_path(tmp_path, "ssh.py") == "lib/x/ssh.py"
    assert resolve_path(tmp_path, "util.py") is None  # two candidates: do not guess
    assert resolve_path(tmp_path, "a/util.py") == "a/util.py"
    assert resolve_path(tmp_path, "nope/ssh.py") is None


def test_prompts_include_pr_context_and_hunk_when_given():
    c = ReviewComment(file="pkg/a.py", line=2, body="why json?", diff_hunk="@@ -1,3 +1,4 @@\n+import json",
                      pr=pr_context(REC, "pkg/a.py"))
    text = prompts.intent_user(c, "code", "")
    assert "<pull_request>" in text and "Parse payloads as JSON" in text and "<diff_hunk_commented_on>" in text
    bare = prompts.intent_user(ReviewComment(file="pkg/a.py", line=2, body="why json?"), "code", "")
    assert "<pull_request>" not in bare and "<diff_hunk_commented_on>" not in bare


def test_coderabbit_findings_match_claude_code_shape(tmp_path):
    import json

    f = tmp_path / "result.json"
    f.write_text(json.dumps({"tools": {"coderabbit": {"findings": [
        {"file": "pkg/a.py", "line": 3, "type": "potential_issue", "comment": "Use x.", "proposed_fix": "- a\n+ b"},
        {"file": "pkg/b.py", "line": None, "type": None, "comment": "Rename.", "proposed_fix": None},
        {"file": "", "line": 1, "type": "x", "comment": "no file", "proposed_fix": None},
        {"file": "pkg/c.py", "line": 1, "type": "x", "comment": "", "proposed_fix": None}]}}}))
    out = coderabbit_findings(f)
    assert [o["file"] for o in out] == ["pkg/a.py", "pkg/b.py"]  # no file or no text: dropped
    assert out[0]["description"] == "Use x.\n\nCodeRabbit's proposed fix:\n- a\n+ b" and out[0]["line"] == 3
    assert out[1]["type"] == "coderabbit" and out[1]["description"] == "Rename."
    assert set(out[0]) == {"file", "line", "type", "description"}


def test_coderabbit_findings_tolerate_a_failed_review(tmp_path):
    f = tmp_path / "result.json"
    f.write_text('{"tools": {"coderabbit": {"success": false, "findings": []}}}')
    assert coderabbit_findings(f) == []


def test_parse_coderabbit_plain_cli_0_9_format():
    link = "\x1b]8;;vscode://file//w/pkg/a.py:44\x07pkg/a.py:44\x1b]8;;\x07"
    rule = "─" * 70
    raw = (f"banner\n{rule}\n  minor [Functional Correctness]\n  → {link}\n\n  Handle empty keyboards.\n\n"
           f"  For [] this raises.\n\n\n{rule}\n  major [Security]\n  → pkg/b.py:7-9\n\n  Escape it.\n\n\n"
           f"{rule}\nReview complete\n2 findings\n")
    got = parse_coderabbit_plain(raw)
    assert [(g["file"], g["line"], g["type"]) for g in got] == [
        ("pkg/a.py", 44, "minor: Functional Correctness"), ("pkg/b.py", 7, "major: Security")]
    assert got[0]["comment"] == "Handle empty keyboards.\n\nFor [] this raises." and got[1]["comment"] == "Escape it."


def test_coderabbit_findings_prefer_the_raw_output(tmp_path):
    (tmp_path / "result.json").write_text('{"tools": {"coderabbit": {"findings": []}}}')
    (tmp_path / "coderabbit.txt").write_text("─" * 20 + "\n  minor [X]\n  → a.py:1\n\n  Fix it.\n\n" + "─" * 20)
    assert [f["file"] for f in coderabbit_findings(tmp_path / "result.json")] == ["a.py"]

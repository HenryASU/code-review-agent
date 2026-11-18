"""What the Track B harness hands crfix besides the comment: PR context, the commented hunk, resolved paths."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))

from run_trackb import hunk_for, pr_context, resolve_path  # noqa: E402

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

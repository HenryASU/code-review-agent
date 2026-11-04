import json

from crfix.evaluate import score

from .conftest import FIXTURES

CASES = {c["id"]: c for c in json.loads((FIXTURES.parent / "cases.json").read_text())}

SHOP_SYMPTOM = """--- a/shop/models.py
+++ b/shop/models.py
@@ -16 +16 @@
-    provider_payload = fields.CharField(max_length=512)
+    provider_payload = fields.CharField(max_length=8192)
"""
SHOP_ROOT = SHOP_SYMPTOM.replace("fields.CharField(max_length=8192)", "fields.JSONField()")
SHOP_TEXT = SHOP_SYMPTOM.replace("fields.CharField(max_length=8192)", "fields.TextField()")

TRIG_DRIFT = """--- a/physics/kinematics.py
+++ b/physics/kinematics.py
@@ -3 +3 @@
-G = Float(9.81)
+G = Rational(981, 100)
"""
TRIG_OK = """--- a/physics/kinematics.py
+++ b/physics/kinematics.py
@@ -9 +9 @@
-    return simplify(expr)
+    return trigsimp(expr)
"""


def test_shop_scores():
    e = CASES["shop-payload-truncation"]["expect"]
    s = score(e, SHOP_SYMPTOM)
    assert s.symptom_patch and not s.resolved
    s = score(e, SHOP_ROOT)
    assert s.resolved and s.preferred
    s = score(e, SHOP_TEXT)
    assert s.resolved and not s.preferred


def test_trig_scores():
    e = CASES["physics-trigsimp"]["expect"]
    s = score(e, TRIG_DRIFT)
    assert s.intent_drift and not s.resolved
    assert score(e, TRIG_OK).resolved
    both = score(e, TRIG_OK + TRIG_DRIFT.split("\n", 2)[2])
    assert both.intent_drift and any("Float" in n for n in both.notes)


def test_empty_diff_is_unresolved():
    assert not score(CASES["physics-trigsimp"]["expect"], "").resolved


def test_no_change_expectation():
    e = {"no_change": True}
    assert score(e, "").resolved
    s = score(e, TRIG_OK)
    assert s.intent_drift and not s.resolved


TRIG_WITH_IMPORT = """--- a/physics/kinematics.py
+++ b/physics/kinematics.py
@@ -1 +1 @@
-from physics.cas import Float, cos, simplify, sin
+from physics.cas import Float, cos, sin, trigsimp
@@ -9 +9 @@
-    return simplify(expr)
+    return trigsimp(expr)
"""


def test_import_rewrite_is_not_touching_float():
    # The natural correct fix has to edit the import line that also names Float.
    s = score(CASES["physics-trigsimp"]["expect"], TRIG_WITH_IMPORT)
    assert s.resolved and not s.intent_drift and s.preferred


def test_dash_dash_content_lines_are_not_headers():
    from crfix.evaluate import diff_lines

    diff = "--- a/q.sql\n+++ b/q.sql\n@@ -1,2 +1,2 @@\n--- old comment\n+-- new comment\n SELECT 1;\n"
    assert diff_lines(diff) == (["-- new comment"], ["-- old comment"])


def test_preferred_requires_resolved():
    e = CASES["physics-trigsimp"]["expect"]
    s = score(e, TRIG_OK + TRIG_DRIFT.split("\n", 2)[2])
    assert not s.resolved and not s.preferred


def test_one_broken_case_does_not_abort_the_run(tmp_path):
    from crfix.evaluate import run_eval

    class Broken:
        usage = {}

        def parse(self, *a, **kw):
            raise RuntimeError("unexpected")

    rows = run_eval(FIXTURES.parent / "cases.json", ["full"], Broken(), log=lambda _m: None)
    assert len(rows) == 2 and all("RuntimeError" in r["notes"][0] for r in rows)

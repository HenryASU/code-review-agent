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

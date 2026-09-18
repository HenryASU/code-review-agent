from crfix.checks import run_checks
from crfix.models import Edit, ReviewComment, ReviewerIntent

SHOP_COMMENT = ReviewComment(file="shop/models.py", line=16, body="payloads get cut off")
TRIG_COMMENT = ReviewComment(file="physics/kinematics.py", line=9, body="Use trigsimp() instead of simplify()")
TRIG_INTENT = ReviewerIntent(
    requested_action="replace_api", directive="swap simplify for trigsimp",
    must_introduce=["trigsimp"], must_remove=["simplify"],
)


def _failed(results):
    return {r.name for r in results if not r.passed}


def test_symptom_patch_is_flagged(shop):
    intent = ReviewerIntent(requested_action="change_type", directive="store payloads without loss")
    bump = Edit(file="shop/models.py", old="CharField(max_length=512)", new="CharField(max_length=4096)")
    results, diff = run_checks(shop, SHOP_COMMENT, intent, [bump])
    assert "not_just_a_limit_bump" in _failed(results)
    assert "+    provider_payload = fields.CharField(max_length=4096)" in diff


def test_type_change_passes(shop):
    intent = ReviewerIntent(requested_action="change_type", directive="store payloads without loss")
    fix = Edit(file="shop/models.py", old="provider_payload = fields.CharField(max_length=512)",
               new="provider_payload = fields.JSONField()")
    results, _ = run_checks(shop, SHOP_COMMENT, intent, [fix])
    assert _failed(results) == set()


def test_intent_drift_is_flagged(physics):
    drift = Edit(file="physics/kinematics.py", old="G = Float(9.81)", new="G = Rational(981, 100)")
    results, _ = run_checks(physics, TRIG_COMMENT, TRIG_INTENT, [drift])
    assert {"introduces:trigsimp", "removes:simplify"} <= _failed(results)


def test_requested_swap_passes(physics):
    fix = [
        Edit(file="physics/kinematics.py", old="from physics.cas import Float, cos, simplify, sin",
             new="from physics.cas import Float, cos, sin, trigsimp"),
        Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return trigsimp(expr)"),
    ]
    results, _ = run_checks(physics, TRIG_COMMENT, TRIG_INTENT, fix)
    assert _failed(results) == set()


def test_word_boundaries(physics):
    # Adding `nsimplify` must not count as keeping `simplify`, nor `trigsimp` as introducing `simp`.
    fix = [Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return nsimplify(trigsimp(expr))")]
    results, _ = run_checks(physics, TRIG_COMMENT, TRIG_INTENT, fix)
    assert "removes:simplify" not in _failed(results)


def test_bad_edits(physics):
    results, diff = run_checks(physics, TRIG_COMMENT, TRIG_INTENT, [Edit(file="physics/kinematics.py", old="G", new="H")])
    assert _failed(results) == {"edits_apply"} and "found" in results[0].detail and diff == ""
    results, _ = run_checks(physics, TRIG_COMMENT, TRIG_INTENT, [Edit(file="../x.py", old="a", new="b")])
    assert "escapes" in results[0].detail


def test_far_away_edit_is_not_local(physics):
    far = ReviewComment(file="physics/other.py", line=500, body="x")
    results, _ = run_checks(physics, far, TRIG_INTENT,
                            [Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return trigsimp(expr)")])
    assert "addresses_commented_code" in _failed(results)

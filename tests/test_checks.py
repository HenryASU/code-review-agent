from crfix.checks import check_no_change, regression_check, run_checks, run_tests
from crfix.models import Edit, FixPlan, ReviewComment, ReviewerIntent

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


# -- no-change outcome -------------------------------------------------------

def _no_change(reason="already handled", edits=()):
    return FixPlan(outcome="no_change", no_change_reason=reason, restated_request="-", root_cause="-",
                   why_not_symptom_fix="-", edits=list(edits))


def test_no_change_needs_reason_and_no_edits(physics):
    question = ReviewerIntent(requested_action="question", directive="why simplify?")
    assert _failed(check_no_change(physics, TRIG_COMMENT, question, _no_change())) == set()
    stray = Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return trigsimp(expr)")
    assert _failed(check_no_change(physics, TRIG_COMMENT, question, _no_change(reason=" ", edits=[stray]))) == {
        "no_change_explained", "no_change_has_no_edits"}


def test_no_change_cannot_skip_an_explicit_request(physics):
    # The reviewer asked for trigsimp instead of simplify; the file still has simplify and no trigsimp.
    failed = _failed(check_no_change(physics, TRIG_COMMENT, TRIG_INTENT, _no_change()))
    assert failed == {"no_change_but_missing:trigsimp", "no_change_but_present:simplify"}


# -- test execution ----------------------------------------------------------


def test_run_tests_uses_scratch_copy(physics):
    target = "physics/kinematics.py"
    before = (physics / target).read_text()
    patched = {target: (before, before.replace("simplify(expr)", "trigsimp(expr)"))}
    cmd = f"grep -q 'trigsimp(expr)' {target}"
    assert run_tests(physics, patched, cmd, timeout=30) == (True, "")
    assert run_tests(physics, {}, cmd, timeout=30)[0] is False
    assert (physics / target).read_text() == before  # the real tree is untouched
    assert run_tests(physics, {}, "sleep 5", timeout=1) == (False, "timed out after 1s")


def test_regression_check():
    assert regression_check(True, (True, ""), "t").passed
    red = regression_check(True, (False, "1 failed"), "t")
    assert not red.passed and "1 failed" in red.detail
    already_red = regression_check(False, (False, "1 failed"), "t")
    assert already_red.passed and "already fails" in already_red.detail


def test_version_number_inside_a_word(physics):
    # Seen live on numpy-12123: `v1.16` must count as introducing `1.16`.
    intent = ReviewerIntent(requested_action="other", directive="say the version", must_introduce=["1.16"])
    fix = [Edit(file="physics/kinematics.py", old="    return simplify(expr)",
                new="    # deprecated since v1.16\n    return simplify(expr)")]
    results, _ = run_checks(physics, TRIG_COMMENT, intent, fix)
    assert "introduces:1.16" not in _failed(results)


def test_quoted_expression_matches_on_its_names(physics):
    # A contract that quotes a whole expression accepts the same names written another way...
    intent = ReviewerIntent(requested_action="replace_api", directive="use trigsimp(expr)",
                            must_introduce=["trigsimp(expr, deep=True)"])
    fix = [Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return trigsimp(expr,  deep = True)")]
    results, _ = run_checks(physics, TRIG_COMMENT, intent, fix)
    assert _failed(results) == set()
    # ...but not when a name is missing.
    fix = [Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return trigsimp(expr)")]
    results, _ = run_checks(physics, TRIG_COMMENT, intent, fix)
    assert "introduces:trigsimp(expr, deep=True)" in _failed(results)


def test_change_already_made_by_an_earlier_fix(physics):
    # Seen live on netbox-10171: an earlier comment's fix already swapped simplify for trigsimp; a later
    # contract asking for the same swap must not be impossible to satisfy.
    fix = [Edit(file="physics/kinematics.py", old="G = Float(9.81)", new="G = Float(9.81)  # m/s^2")]
    earlier = ("    return simplify(expr)", "    return trigsimp(expr)")
    results, _ = run_checks(physics, TRIG_COMMENT, TRIG_INTENT, fix, earlier=earlier)
    assert {"introduces:trigsimp", "removes:simplify"}.isdisjoint(_failed(results))
    # Without that history the same fix still fails: the relaxation is only for crfix's own earlier fixes.
    results, _ = run_checks(physics, TRIG_COMMENT, TRIG_INTENT, fix)
    assert {"introduces:trigsimp", "removes:simplify"} <= _failed(results)


# -- review fixes ------------------------------------------------------------

SHOP_JSON = Edit(file="shop/models.py", old="provider_payload = fields.CharField(max_length=512)",
                 new="provider_payload = fields.JSONField()")
SHOP_TYPE_INTENT = ReviewerIntent(requested_action="change_type", directive="store payloads as JSON",
                                  must_introduce=["JSONField"], must_remove=["CharField"])


def test_qualified_names_count_for_introduce_and_remove(shop):
    # `fields.JSONField` introduces JSONField; `fields.CharField` removed is CharField removed.
    assert _failed(run_checks(shop, SHOP_COMMENT, SHOP_TYPE_INTENT, [SHOP_JSON])[0]) == set()


def test_no_change_sees_qualified_names(shop):
    # The file still says `fields.CharField` and has no JSONField: "no change" must be rejected on both counts.
    failed = _failed(check_no_change(shop, SHOP_COMMENT, SHOP_TYPE_INTENT, _no_change()))
    assert failed == {"no_change_but_missing:JSONField", "no_change_but_present:CharField"}


def test_dotted_identifier_still_matches_exactly(shop):
    intent = ReviewerIntent(requested_action="replace_api", directive="-", must_introduce=["fields.JSONField"])
    assert _failed(run_checks(shop, SHOP_COMMENT, intent, [SHOP_JSON])[0]) == set()
    intent = ReviewerIntent(requested_action="replace_api", directive="-", must_introduce=["models.JSONField"])
    assert "introduces:models.JSONField" in _failed(run_checks(shop, SHOP_COMMENT, intent, [SHOP_JSON])[0])


def test_unreadable_files_are_tool_errors_not_crashes(shop):
    (shop / "shop/latin1.py").write_bytes(b"name = 'caf\xe9'\n")
    for bad in (Edit(file="shop/latin1.py", old="name", new="n"), Edit(file="shop", old="a", new="b"),
                Edit(file="shop/missing.py", old="a", new="b")):
        results, diff = run_checks(shop, SHOP_COMMENT, SHOP_TYPE_INTENT, [bad])
        assert _failed(results) == {"edits_apply"} and diff == "", results[0].detail
    latin = ReviewComment(file="shop/latin1.py", line=1, body="x")
    assert check_no_change(shop, latin, SHOP_TYPE_INTENT, _no_change())  # no UnicodeDecodeError


def test_path_spellings_are_one_file(shop):
    edits = [Edit(file="./shop/models.py", old="provider_payload = fields.CharField(max_length=512)",
                  new="provider_payload = fields.JSONField()"),
             Edit(file="shop//models.py", old="class Order:", new="class Order:  # payments")]
    results, diff = run_checks(shop, SHOP_COMMENT, SHOP_TYPE_INTENT, edits)
    assert _failed(results) == set()
    assert diff.count("+++ b/shop/models.py") == 1
    dotted = ReviewComment(file="./shop/models.py", line=16, body="x")
    assert "addresses_commented_code" not in _failed(run_checks(shop, dotted, SHOP_TYPE_INTENT, [SHOP_JSON])[0])


def test_crlf_files_keep_their_line_endings(shop):
    from crfix.checks import apply_edits, write_source

    path = shop / "shop/models.py"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    files = apply_edits(shop, [SHOP_JSON])  # `old` written with \n still matches
    write_source(path, files["shop/models.py"][1])
    raw = path.read_bytes()
    assert b"fields.JSONField()\r\n" in raw and raw.count(b"\n") == raw.count(b"\r\n")

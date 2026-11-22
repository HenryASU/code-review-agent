"""Pipeline orchestration and the tool loop, exercised without network access."""

from types import SimpleNamespace

import pytest

from crfix.history import HistoryStore
from crfix.llm import LLM, LLMError, Tool, inline_refs
from crfix.models import Edit, FixPlan, ReviewComment, ReviewerIntent, Verdict
from crfix.pipeline import Config, Resolver
from crfix.repomap import JediIndex

TRIG = ReviewComment(file="physics/kinematics.py", line=9, body="Use trigsimp() here instead of simplify().")

DRIFT_PLAN = FixPlan(
    restated_request="make g exact", root_cause="float constant", why_not_symptom_fix="-", edits=[
        Edit(file="physics/kinematics.py", old="G = Float(9.81)", new="G = Rational(981, 100)")])
GOOD_PLAN = FixPlan(
    restated_request="swap simplify for trigsimp", root_cause="simplify leaves trig form", why_not_symptom_fix="-",
    edits=[Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return trigsimp(expr)")])


class ScriptedLLM(LLM):
    """Replays scripted submissions through the real `validate` callback."""

    def __init__(self, intent, submissions, verdicts=()):
        self.intent, self.submissions, self.verdicts = intent, list(submissions), list(verdicts)
        self.rejections: list[str] = []
        self.fix_prompts: list[str] = []
        self.usage = {}

    def parse(self, system, user, schema):
        return self.intent if schema is ReviewerIntent else self.verdicts.pop(0)

    def run_tools(self, system, user, tools, submit_name, submit_schema, validate=None, **_):
        self.fix_prompts.append(user)
        while self.submissions:
            plan = self.submissions.pop(0)
            problem = validate(plan) if validate else None
            if problem is None:
                return plan
            self.rejections.append(problem)
        raise LLMError("out of submissions")


INTENT = ReviewerIntent(requested_action="replace_api", directive="use trigsimp instead of simplify",
                        must_introduce=["trigsimp"], must_remove=["simplify"], out_of_scope=["numeric type of G"])


def _resolver(physics, llm, **cfg):
    history = HistoryStore.load(physics / "history.jsonl")
    return Resolver(JediIndex(physics), history, llm, Config(**cfg))


def test_drift_is_rejected_in_loop_then_fixed(physics):
    llm = ScriptedLLM(INTENT, [DRIFT_PLAN, GOOD_PLAN], [Verdict(addresses_request=True, fixes_root_cause=True,
                                                                  scope_ok=True, reasoning="ok")])
    res = _resolver(physics, llm).resolve(TRIG)
    assert res.plan is GOOD_PLAN and res.accepted
    assert "introduces:trigsimp" in llm.rejections[0]
    assert "+    return trigsimp(expr)" in res.diff
    assert [p.pr for p in res.precedents] == [88]
    assert 'pr="88"' in llm.fix_prompts[0]  # precedent reaches the fixer
    # Nothing is written unless apply() is called.
    assert "simplify(expr)" in (physics / "physics/kinematics.py").read_text()


def test_judge_rejection_triggers_retry_with_feedback(physics):
    verdicts = [Verdict(addresses_request=False, fixes_root_cause=True, scope_ok=True, reasoning="wrong call swapped"),
                Verdict(addresses_request=True, fixes_root_cause=True, scope_ok=True, reasoning="ok")]
    llm = ScriptedLLM(INTENT, [GOOD_PLAN, GOOD_PLAN], verdicts)
    res = _resolver(physics, llm).resolve(TRIG)
    assert res.attempts == 2 and res.accepted
    assert "wrong call swapped" in llm.fix_prompts[1]


def test_apply_writes_files(physics):
    llm = ScriptedLLM(INTENT, [GOOD_PLAN])
    r = _resolver(physics, llm, use_judge=False)
    written = r.apply(r.resolve(TRIG))
    assert written == ["physics/kinematics.py"]
    assert "return trigsimp(expr)" in (physics / "physics/kinematics.py").read_text()


def test_tools_respect_ablations(physics):
    names = lambda r: {t.name for t in r.tools()}
    assert {"find_definition", "find_references", "search_review_history"} <= names(_resolver(physics, None))
    assert names(_resolver(physics, None, use_repo_map=False, use_history=False)) == {"read_file", "search_code"}


def test_search_code_skips_venv(physics):
    (physics / ".venv").mkdir()
    (physics / ".venv" / "x.py").write_text("simplify\n")
    out = _resolver(physics, None)._search_code(r"\bsimplify\(")
    assert "kinematics.py:9" in out and ".venv" not in out


# -- LLM.run_tools against a fake Anthropic client ------------------------------


def _block(**kw):
    return SimpleNamespace(**kw)


def _resp(*content, stop="tool_use"):
    return SimpleNamespace(content=list(content), stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=10, output_tokens=5))


class FakeMessages:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def create(self, **kw):
        self.calls.append({**kw, "messages": list(kw["messages"])})  # snapshot: the loop keeps appending
        return self.responses.pop(0)


def _fake_llm(responses):
    msgs = FakeMessages(responses)
    client = SimpleNamespace(beta=SimpleNamespace(messages=msgs))
    return LLM(client=client), msgs


def test_run_tools_loop():
    good = GOOD_PLAN.model_dump()
    llm, msgs = _fake_llm([
        _resp(_block(type="tool_use", id="t1", name="read_file", input={"path": "x"}),
              _block(type="tool_use", id="t2", name="echo", input={"text": "hi"})),
        _resp(_block(type="tool_use", id="t3", name="submit_fix_plan", input={"edits": "nope"})),
        _resp(_block(type="text", text="thinking out loud"), stop="end_turn"),
        _resp(_block(type="tool_use", id="t4", name="submit_fix_plan", input=good)),
    ])
    echo = Tool("echo", "echo", {"type": "object"}, lambda text: text.upper())
    read = Tool("read_file", "read", {"type": "object"}, lambda path, start_line: "")
    plan = llm.run_tools("sys", "user", [echo, read], "submit_fix_plan", FixPlan)
    assert plan == GOOD_PLAN

    # Both results of turn 1 go back in one user message; the bad-args call is an error result.
    turn1 = msgs.calls[1]["messages"][2]["content"]
    assert [r["tool_use_id"] for r in turn1] == ["t1", "t2"]
    assert turn1[0]["is_error"] and "bad arguments" in turn1[0]["content"]
    assert turn1[1] == {"type": "tool_result", "tool_use_id": "t2", "content": "HI", "is_error": False}
    # Schema errors on submit are fed back, text-only turns are nudged.
    assert "does not match schema" in msgs.calls[2]["messages"][-1]["content"][0]["content"]
    assert "call submit_fix_plan" in msgs.calls[3]["messages"][-1]["content"]
    # Defaults: adaptive thinking, effort, server-side fallbacks.
    kw = msgs.calls[0]
    assert kw["thinking"] == {"type": "adaptive"} and kw["fallbacks"] == "default"
    assert kw["model"] == "claude-opus-5"
    submit_spec = kw["tools"][-1]
    assert "$ref" not in str(submit_spec["input_schema"]) and submit_spec["name"] == "submit_fix_plan"
    assert kw["cache_control"] == {"type": "ephemeral"}
    assert llm.usage == {"input_tokens": 40, "output_tokens": 20,
                         "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


def test_run_tools_input_token_cap():
    # Each fake turn reports 10 input tokens and never submits: the cap stops the loop before max_turns.
    looping = [_resp(_block(type="tool_use", id=f"t{i}", name="nope", input={})) for i in range(10)]
    llm, msgs = _fake_llm(looping)
    with pytest.raises(LLMError, match="within 25 input tokens"):
        llm.run_tools("s", "u", [], "submit_fix_plan", FixPlan, max_input_tokens=25)
    assert len(msgs.calls) == 3


def test_run_tools_refusal():
    llm, _ = _fake_llm([_resp(stop="refusal")])
    with pytest.raises(LLMError, match="declined"):
        llm.run_tools("s", "u", [], "submit_fix_plan", FixPlan)


def test_inline_refs():
    schema = inline_refs(FixPlan.model_json_schema())
    assert schema["properties"]["edits"]["items"]["properties"]["old"]["type"] == "string"


# -- no-change outcome and test execution in the loop ---------------------------

QUESTION = ReviewComment(file="physics/kinematics.py", line=9, body="Is simplify() fast enough here?")
NO_CHANGE = FixPlan(outcome="no_change", no_change_reason="question only; simplify is the intended call here",
                    restated_request="is simplify fast enough", root_cause="-", why_not_symptom_fix="-")


def test_no_change_is_rejected_when_request_is_explicit(physics):
    llm = ScriptedLLM(INTENT, [NO_CHANGE, GOOD_PLAN])
    res = _resolver(physics, llm, use_judge=False).resolve(TRIG)
    assert "no_change_but_missing:trigsimp" in llm.rejections[0]
    assert res.plan is GOOD_PLAN and not res.no_change


def test_no_change_accepted_and_judged(physics, monkeypatch):
    intent = ReviewerIntent(requested_action="question", directive="is simplify fast enough here")
    llm = ScriptedLLM(intent, [NO_CHANGE], [Verdict(addresses_request=True, fixes_root_cause=True,
                                                     scope_ok=True, reasoning="ok")])
    seen = []
    real_parse = llm.parse
    monkeypatch.setattr(llm, "parse", lambda s, u, schema: (seen.append(u), real_parse(s, u, schema))[1])
    r = _resolver(physics, llm)
    res = r.resolve(QUESTION)
    assert res.accepted and res.no_change and res.diff == "" and not llm.rejections
    assert "needs no code change" in seen[-1] and "<diff>" not in seen[-1]
    assert r.apply(res) == []


def test_test_command_regression_fed_back(physics):
    # The "suite" passes while simplify is still imported: `breaks` drops that import, GOOD_PLAN keeps it.
    swap_import = Edit(file="physics/kinematics.py", old="from physics.cas import Float, cos, simplify, sin",
                       new="from physics.cas import Float, cos, sin, trigsimp")
    breaks = FixPlan(restated_request="swap", root_cause="-", why_not_symptom_fix="-", edits=[swap_import] + GOOD_PLAN.edits)
    keeps = GOOD_PLAN
    llm = ScriptedLLM(INTENT, [breaks, keeps])
    cmd = "grep -q 'import Float, cos, simplify' physics/kinematics.py"
    res = _resolver(physics, llm, use_judge=False, test_command=cmd, test_timeout=30).resolve(TRIG)
    assert "tests_pass" in llm.rejections[0] and "passes before the fix" in llm.rejections[0]
    assert res.plan is keeps and {c.name for c in res.checks} >= {"tests_pass"} and res.accepted


def test_test_command_not_run_on_structurally_bad_plan(physics):
    llm = ScriptedLLM(INTENT, [DRIFT_PLAN, GOOD_PLAN])
    r = _resolver(physics, llm, use_judge=False, test_command="exit 1", test_timeout=30)
    r.resolve(TRIG)
    assert "tests_pass" not in llm.rejections[0]  # drift was caught first; tests never ran for it


# -- review fixes ------------------------------------------------------------------

OK = Verdict(addresses_request=True, fixes_root_cause=True, scope_ok=True, reasoning="ok")
OUT_OF_SCOPE = Verdict(addresses_request=True, fixes_root_cause=True, scope_ok=False, reasoning="also edits G")


def test_scope_rejection_is_not_accepted(physics):
    llm = ScriptedLLM(INTENT, [GOOD_PLAN, GOOD_PLAN], [OUT_OF_SCOPE, OUT_OF_SCOPE])
    res = _resolver(physics, llm).resolve(TRIG)
    assert res.attempts == 2 and not res.accepted  # --apply must not write this


def test_failed_retry_keeps_the_earlier_attempt(physics):
    class FailsSecond(ScriptedLLM):
        calls = 0

        def run_tools(self, *a, **kw):
            FailsSecond.calls += 1
            if FailsSecond.calls == 2:
                raise LLMError("no accepted submit_fix_plan after 30 turns")
            return super().run_tools(*a, **kw)

    llm = FailsSecond(INTENT, [GOOD_PLAN], [OUT_OF_SCOPE])
    res = _resolver(physics, llm).resolve(TRIG)
    assert res.plan is GOOD_PLAN and res.attempts == 1 and "+    return trigsimp(expr)" in res.diff
    assert res.verdict is OUT_OF_SCOPE and not res.accepted


def test_first_attempt_failure_still_raises(physics):
    llm = ScriptedLLM(INTENT, [])
    with pytest.raises(LLMError):
        _resolver(physics, llm).resolve(TRIG)


def test_two_submissions_in_one_turn_keep_diff_and_plan_together(physics):
    """The first passing submission wins and nothing after it is validated, so `validate`'s side state
    (diff, checks) belongs to the returned plan."""
    seen = []
    llm, _ = _fake_llm([_resp(
        _block(type="tool_use", id="a", name="submit_fix_plan", input=GOOD_PLAN.model_dump()),
        _block(type="tool_use", id="b", name="submit_fix_plan", input=DRIFT_PLAN.model_dump()),
    )])
    plan = llm.run_tools("s", "u", [], "submit_fix_plan", FixPlan, validate=lambda p: seen.append(p) or None)
    assert plan == GOOD_PLAN and seen == [GOOD_PLAN]


def test_validate_exception_goes_back_to_the_model():
    def explode(_plan):
        raise UnicodeDecodeError("utf-8", b"\xe9", 0, 1, "invalid continuation byte")

    llm, msgs = _fake_llm([
        _resp(_block(type="tool_use", id="a", name="submit_fix_plan", input=GOOD_PLAN.model_dump())),
        _resp(_block(type="tool_use", id="b", name="submit_fix_plan", input=GOOD_PLAN.model_dump())),
    ])
    calls = iter([explode, lambda _p: None])
    plan = llm.run_tools("s", "u", [], "submit_fix_plan", FixPlan, validate=lambda p: next(calls)(p))
    assert plan == GOOD_PLAN
    fed_back = msgs.calls[1]["messages"][-1]["content"][0]
    assert fed_back["is_error"] and "could not be checked" in fed_back["content"]

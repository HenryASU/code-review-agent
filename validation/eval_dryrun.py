"""Idea B: dry-run the whole `crfix eval` harness with scripted stand-in models (no API calls).

Before money is spent on live eval runs, check that the harness itself is sound: the real Resolver,
real checks, real scorer and every ablation variant run end to end, with the model replaced by
scripted behaviours whose correct label is known:

  oracle    submits the project's preferred fix           -> resolved in every variant
  symptom   bumps max_length (shop case only)             -> blocked by checks when the intent stage
                                                              is on; scored symptom_patch in baseline
  drifter   rewrites G = Float(...) (physics case only)   -> blocked by checks when the intent stage
                                                              is on; scored intent_drift in baseline
  crasher   raises an unexpected exception                -> one error row, the run continues

The "blocked" outcome is the pipeline doing its job: the in-loop checks refuse the bad plan, and a
model that only ever resubmits it runs out of turns.

    .venv/bin/python validation/eval_dryrun.py > validation/results/idea_b_eval_dryrun.txt
"""
from __future__ import annotations

import sys
from pathlib import Path

from crfix.evaluate import VARIANTS, run_eval
from crfix.llm import LLMError
from crfix.models import Edit, FixPlan, ReviewerIntent, Verdict

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases.json"

INTENTS = {
    "shop/models.py": ReviewerIntent(requested_action="change_type", directive="store provider payloads without loss",
                                     reported_symptom="payloads get cut off", out_of_scope=["max_length"]),
    "physics/kinematics.py": ReviewerIntent(requested_action="replace_api", directive="use trigsimp instead of simplify",
                                            must_introduce=["trigsimp"], must_remove=["simplify"],
                                            out_of_scope=["numeric type of G"]),
}


def _plan(*edits: Edit) -> FixPlan:
    return FixPlan(restated_request="-", root_cause="-", why_not_symptom_fix="-", edits=list(edits))


ORACLE = {
    "shop/models.py": _plan(Edit(file="shop/models.py", old="provider_payload = fields.CharField(max_length=512)",
                                 new="provider_payload = fields.JSONField()")),
    "physics/kinematics.py": _plan(
        Edit(file="physics/kinematics.py", old="from physics.cas import Float, cos, simplify, sin",
             new="from physics.cas import Float, cos, sin, trigsimp"),
        Edit(file="physics/kinematics.py", old="    return simplify(expr)", new="    return trigsimp(expr)")),
}
SYMPTOM = {"shop/models.py": _plan(Edit(file="shop/models.py", old="CharField(max_length=512)",
                                        new="CharField(max_length=4096)"))}
DRIFT = {"physics/kinematics.py": _plan(Edit(file="physics/kinematics.py", old="G = Float(9.81)",
                                             new="G = Rational(981, 100)"))}


class Scripted:
    """Stands in for crfix.llm.LLM. Always submits the same plan for a case; a rejected plan is resubmitted
    until the turn budget runs out, as a model that cannot be talked out of it would."""

    def __init__(self, plans: dict[str, FixPlan], max_turns: int = 3, crash: bool = False):
        self.plans, self.max_turns, self.crash = plans, max_turns, crash
        self.usage: dict = {}
        self.rejections: list[str] = []

    def _case(self, text: str) -> str:
        return next(f for f in INTENTS if f in text)

    def parse(self, system, user, schema):
        if self.crash:
            raise RuntimeError("scripted crash")
        if schema is ReviewerIntent:
            return INTENTS[self._case(user)]
        return Verdict(addresses_request=True, fixes_root_cause=True, scope_ok=True, reasoning="scripted")

    def run_tools(self, system, user, tools, submit_name, submit_schema, validate=None, **_):
        if self.crash:
            raise RuntimeError("scripted crash")
        plan = self.plans.get(self._case(user))
        if plan is None:
            raise LLMError("no scripted plan for this case")
        for _ in range(self.max_turns):
            problem = validate(plan) if validate else None
            if problem is None:
                return plan
            self.rejections.append(problem)
        raise LLMError(f"no accepted {submit_name} after {self.max_turns} turns (blocked by checks)")


def outcome(row: dict) -> str:
    if row["notes"] and row["notes"][0].startswith("error:"):
        note = row["notes"][0]
        return "blocked" if "blocked by checks" in note else "n/a" if "no scripted plan" in note else "error"
    if row["resolved"]:
        return "resolved"
    return "symptom_patch" if row["symptom_patch"] else "intent_drift" if row["intent_drift"] else "unresolved"


def matrix() -> dict[tuple[str, str, str], str]:
    out = {}
    for model, llm in (("oracle", Scripted(ORACLE)), ("symptom", Scripted(SYMPTOM)), ("drifter", Scripted(DRIFT)),
                       ("crasher", Scripted({}, crash=True))):
        for row in run_eval(CASES, list(VARIANTS), llm, log=lambda _m: None):
            out[(model, row["case"], row["variant"])] = outcome(row)
    return out


def main() -> None:
    m = matrix()
    variants = list(VARIANTS)
    print(f"{'model':<9} {'case':<26} " + " ".join(f"{v:<13}" for v in variants))
    for model, case in sorted({(k[0], k[1]) for k in m}, key=lambda k: ("oracle symptom drifter crasher".index(k[0]), k[1])):
        print(f"{model:<9} {case:<26} " + " ".join(f"{m[(model, case, v)]:<13}" for v in variants))


if __name__ == "__main__":
    sys.exit(main())

"""The eval harness end to end with scripted models (validation/eval_dryrun.py), so a broken scorer,
variant wiring or error handling shows up before money is spent on a live `crfix eval`."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "eval_dryrun", Path(__file__).resolve().parents[1] / "validation" / "eval_dryrun.py")
dryrun = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dryrun)

WITH_INTENT = ("full", "no_history", "no_repo_map")


def test_eval_harness_labels_every_scripted_behaviour():
    m = dryrun.matrix()
    for variant in (*WITH_INTENT, "baseline"):
        assert m[("oracle", "physics-trigsimp", variant)] == "resolved"
        assert m[("oracle", "shop-payload-truncation", variant)] == "resolved"
        assert m[("crasher", "physics-trigsimp", variant)] == "error"  # recorded, run continued
    for variant in WITH_INTENT:  # the intent stage + in-loop checks refuse the bad plans ...
        assert m[("symptom", "shop-payload-truncation", variant)] == "blocked"
        assert m[("drifter", "physics-trigsimp", variant)] == "blocked"
    # ... and without them the scorer still names the failure mode
    assert m[("symptom", "shop-payload-truncation", "baseline")] == "symptom_patch"
    assert m[("drifter", "physics-trigsimp", "baseline")] == "intent_drift"

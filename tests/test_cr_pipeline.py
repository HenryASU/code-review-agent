"""Deciding whether a fixer run was a real attempt or died on a usage cap / API error."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))

from cr_pipeline import crfix_failed, stock_failed  # noqa: E402


def write(tmp_path, obj, name="result.json"):
    p = tmp_path / name
    p.write_text(json.dumps(obj))
    return p


def test_crfix_failure_detection(tmp_path):
    assert crfix_failed(write(tmp_path, {"findings": [{"accepted": True}, {"no_change": True}]})) is None
    assert "boom" in crfix_failed(write(tmp_path, {"error": "RuntimeError: boom"}))
    capped = {"findings": [{"error": "UsageLimitError: You've hit your session limit"}]}
    assert "session limit" in crfix_failed(write(tmp_path, capped))
    assert crfix_failed(write(tmp_path, {"findings": [{"error": "ValueError: bad edit"}]})) is None  # crfix's own failure


def test_stock_failure_detection(tmp_path):
    no_change = {"test_results": [{"error": "Agent made no changes", "test_passed": False}]}
    res = write(tmp_path, no_change)
    capped, real = tmp_path / "capped.log", tmp_path / "real.log"
    capped.write_text("Claude Code returned (rc=1, output=60 chars)")
    real.write_text("Claude Code returned (rc=0, output=4000 chars)")
    assert "usage cap" in stock_failed(res, capped)
    assert stock_failed(res, real) is None  # the agent really chose to change nothing
    assert stock_failed(write(tmp_path, {"test_results": [{"test_passed": True}]}, "ok.json"), capped) is None


def test_stock_failure_when_the_container_never_started(tmp_path):
    res = write(tmp_path, {"results": [{"test_passed": False, "error": "Agent made no changes"}], "agent_diff": ""})
    log = tmp_path / "s.log"
    log.write_text("ERROR Error processing instance\nRuntimeError: Failed to start container 'x': pull access denied\n")
    assert "Failed to start container" in stock_failed(res, log)


def test_told_to_wait_reads_the_rate_limit_message():
    from collect_coderabbit import told_to_wait

    msg = "or wait for the free limit to reset. You can wait 45 minutes for the limit to reset. https://app"
    assert told_to_wait(msg) == 45 * 60
    assert told_to_wait("Please wait\n2 hours before trying again") == 7200
    assert told_to_wait("You can wait 30 seconds") == 30
    assert told_to_wait("Review complete") is None

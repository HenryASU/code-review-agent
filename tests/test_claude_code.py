"""The `claude -p` backend, against a fake `claude` executable that speaks MCP to crfix's tool server."""

import json
import sys
import textwrap

import pytest

from crfix.claude_code import ClaudeCodeLLM
from crfix.llm import LLMError, Tool, make_llm
from crfix.models import Edit, FixPlan, Verdict

FAKE = textwrap.dedent('''\
    import json, os, sys, urllib.request

    argv = sys.argv[1:]
    prompt = sys.stdin.read()
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"argv": argv, "prompt": prompt, "api_key": os.environ.get("ANTHROPIC_API_KEY"),
                            "no_cache": os.environ.get("DISABLE_PROMPT_CACHING")}) + "\\n")

    def emit(obj):
        print(json.dumps(obj), flush=True)

    usage = {"input_tokens": 100, "output_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 50}
    if os.environ.get("FAKE_LIMIT_FILE") and not os.path.exists(os.environ["FAKE_LIMIT_FILE"]):
        open(os.environ["FAKE_LIMIT_FILE"], "w").close()  # capped on the first call only
        emit({"type": "result", "subtype": "success", "is_error": True, "usage": usage,
              "result": os.environ.get("FAKE_LIMIT_TEXT", "You've hit your session limit · resets 7pm (America/Phoenix)")})
        sys.exit(1)
    if "--json-schema" in argv:
        emit({"type": "result", "subtype": "success", "is_error": False, "usage": usage, "total_cost_usd": 0.01,
              "structured_output": json.loads(os.environ["FAKE_STRUCTURED"])})
        sys.exit(0)

    url = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"]["crfix"]["url"]
    def rpc(method, params=None, id=1):
        req = urllib.request.Request(url, json.dumps({"jsonrpc": "2.0", "id": id, "method": method,
                                     "params": params or {}}).encode(), {"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req).read())["result"]

    rpc("initialize", {"protocolVersion": "2025-06-18"})
    names = [t["name"] for t in rpc("tools/list")["tools"]]
    emit({"type": "system", "subtype": "init", "tools": names})
    for i, (name, args) in enumerate(json.loads(os.environ["FAKE_CALLS"])):
        emit({"type": "assistant", "message": {"id": f"m{i}", "usage": usage, "content": []}})
        emit({"type": "assistant", "message": {"id": f"m{i}", "usage": usage, "content": []}})  # same message again
        out = rpc("tools/call", {"name": name, "arguments": args}, id=i + 2)
        emit({"type": "user", "tool": name, "text": out["content"][0]["text"], "isError": out["isError"]})
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 3, "usage": usage})
''')

GOOD = {"outcome": "edit", "restated_request": "q", "root_cause": "r", "why_not_symptom_fix": "w",
        "edits": [{"file": "a.py", "old": "x", "new": "y"}]}
BAD = {**GOOD, "edits": [{"file": "a.py", "old": "x", "new": "x"}]}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(f"#!{sys.executable}\n{FAKE}")
    exe.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-reach-the-child")

    def calls():
        return [json.loads(l) for l in log.read_text().splitlines()]

    return ClaudeCodeLLM(model="claude-sonnet-4-6", claude_bin=str(exe)), calls


def test_parse_returns_structured_output(fake, monkeypatch):
    llm, calls = fake
    verdict = {"addresses_request": True, "fixes_root_cause": True, "scope_ok": True, "reasoning": "ok"}
    monkeypatch.setenv("FAKE_STRUCTURED", json.dumps(verdict))
    assert llm.parse("sys", "judge this", Verdict) == Verdict(**verdict)
    (call,) = calls()
    argv = call["argv"]
    assert call["prompt"] == "judge this" and call["api_key"] is None  # subscription, never the API key
    assert argv[argv.index("--tools") + 1] == "" and argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--model") + 1] == "claude-sonnet-4-6" and argv[argv.index("--system-prompt") + 1] == "sys"
    assert llm.usage["input_tokens"] == 100 and llm.usage["cache_read_input_tokens"] == 50


def test_parse_rejects_output_that_does_not_match(fake, monkeypatch):
    llm, _ = fake
    monkeypatch.setenv("FAKE_STRUCTURED", json.dumps({"reasoning": "missing fields"}))
    with pytest.raises(LLMError, match="does not match Verdict"):
        llm.parse("sys", "u", Verdict)


def test_tool_loop_feeds_check_failures_back_and_stops_on_acceptance(fake, monkeypatch):
    llm, calls = fake
    monkeypatch.setenv("FAKE_CALLS", json.dumps([
        ["read_file", {"path": "a.py", "start_line": 1, "end_line": 2}],
        ["read_file", {"bogus": 1}],
        ["submit_fix_plan", BAD],
        ["submit_fix_plan", GOOD],
        ["read_file", {"path": "a.py", "start_line": 1, "end_line": 2}],  # never reached: stopped on acceptance
    ]))
    seen, events = [], []
    read = Tool("read_file", "read", {"type": "object"}, lambda path, start_line, end_line: f"{path}:{start_line}")

    def validate(plan):
        seen.append(plan)
        return "- not_just_a_limit_bump: nothing changed" if plan.edits[0].new == "x" else None

    plan = llm.run_tools("sys", "fix it", [read], "submit_fix_plan", FixPlan, validate=validate,
                         on_event=lambda name, detail: events.append((name, detail)))
    assert plan.edits == [Edit(file="a.py", old="x", new="y")]
    assert len(seen) == 2  # the rejected plan, then the accepted one
    assert [e[0] for e in events] == ["read_file", "read_file", "submit", "submit"]
    assert "nothing changed" in events[2][1] and events[3][1] == "accepted"
    assert llm.usage["input_tokens"] == 400  # 4 messages, each counted once despite repeated events
    argv = calls()[0]["argv"]
    assert argv[argv.index("--allowedTools") + 1] == "mcp__crfix__*"
    assert "mcp__crfix__submit_fix_plan" in calls()[0]["prompt"]


def test_tool_loop_without_acceptance_is_an_error(fake, monkeypatch):
    llm, _ = fake
    monkeypatch.setenv("FAKE_CALLS", json.dumps([["submit_fix_plan", {"outcome": "edit"}]]))  # fails the schema
    with pytest.raises(LLMError, match="no accepted submit_fix_plan"):
        llm.run_tools("sys", "u", [], "submit_fix_plan", FixPlan)


def test_input_token_cap_stops_the_loop(fake, monkeypatch):
    llm, _ = fake
    monkeypatch.setenv("FAKE_CALLS", json.dumps([["submit_fix_plan", BAD]] * 5))
    with pytest.raises(LLMError, match="within 300 input tokens"):
        llm.run_tools("sys", "u", [], "submit_fix_plan", FixPlan, validate=lambda p: "rejected", max_input_tokens=300)


def test_make_llm_picks_the_backend(fake, monkeypatch):
    llm, _ = fake
    monkeypatch.setenv("PATH", str(__import__("pathlib").Path(llm.claude_bin).parent))
    assert isinstance(make_llm("claude-code"), ClaudeCodeLLM)
    with pytest.raises(ValueError):
        make_llm("nope")


def test_usage_cap_is_waited_out_not_reported_as_a_failure(fake, monkeypatch, tmp_path):
    llm, calls = fake
    llm.limit_wait, llm.log = 0, lambda msg: None
    monkeypatch.setenv("FAKE_LIMIT_FILE", str(tmp_path / "capped"))
    verdict = {"addresses_request": True, "fixes_root_cause": True, "scope_ok": True, "reasoning": "ok"}
    monkeypatch.setenv("FAKE_STRUCTURED", json.dumps(verdict))
    assert llm.parse("sys", "u", Verdict) == Verdict(**verdict)
    assert len(calls()) == 2  # capped once, then retried


def test_usage_cap_gives_up_after_the_max_wait(fake, monkeypatch, tmp_path):
    from crfix.claude_code import UsageLimitError

    llm, _ = fake
    llm.limit_wait, llm.limit_max_wait, llm.log = 0, 0, lambda msg: None
    monkeypatch.setenv("FAKE_LIMIT_FILE", str(tmp_path / "capped"))
    with pytest.raises(UsageLimitError):
        llm.parse("sys", "u", Verdict)


def test_one_shot_calls_skip_caching_and_use_parse_effort_fix_loop_does_not(fake, monkeypatch):
    llm, calls = fake
    verdict = {"addresses_request": True, "fixes_root_cause": True, "scope_ok": True, "reasoning": "ok"}
    monkeypatch.setenv("FAKE_STRUCTURED", json.dumps(verdict))
    llm.parse("sys", "u", Verdict)
    monkeypatch.setenv("FAKE_CALLS", json.dumps([["submit_fix_plan", GOOD]]))
    llm.run_tools("sys", "u", [], "submit_fix_plan", FixPlan)
    parse_call, loop_call = calls()
    assert parse_call["no_cache"] == "1" and loop_call["no_cache"] is None
    effort = lambda c: c["argv"][c["argv"].index("--effort") + 1]  # noqa: E731
    assert effort(parse_call) == "medium" and effort(loop_call) == "high"


def test_transient_api_errors_are_retried(fake, monkeypatch, tmp_path):
    llm, calls = fake
    llm.transient_wait, llm.log = 0, lambda msg: None
    monkeypatch.setenv("FAKE_LIMIT_FILE", str(tmp_path / "once"))
    monkeypatch.setenv("FAKE_LIMIT_TEXT", "API Error: Can't reach the API. Check your connection.")
    verdict = {"addresses_request": True, "fixes_root_cause": True, "scope_ok": True, "reasoning": "ok"}
    monkeypatch.setenv("FAKE_STRUCTURED", json.dumps(verdict))
    assert llm.parse("sys", "u", Verdict) == Verdict(**verdict)
    assert len(calls()) == 2

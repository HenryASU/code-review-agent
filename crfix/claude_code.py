"""LLM backend that runs on a Claude subscription by driving Claude Code headless (`claude -p`).

Same interface as `llm.LLM`, so the pipeline does not know which backend it has:
- `parse` runs `claude -p --json-schema` and validates `structured_output` against the Pydantic schema.
- `run_tools` serves crfix's tools (and the submission tool) from a small MCP server inside this process,
  over localhost HTTP, and lets Claude Code call them. Check failures go back to the model as tool errors,
  exactly as in `LLM.run_tools`; the first accepted submission ends the run.

Claude Code's built-in tools, settings, hooks, plugins and CLAUDE.md files are all turned off, and
ANTHROPIC_API_KEY is removed from the child's environment so the subscription login is what gets used.
`usage` keeps the same keys as `LLM.usage`, so cost reporting stays comparable (it is list-price
equivalent: the subscription is not billed per token).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, TypeVar

from pydantic import BaseModel, ValidationError

from .llm import DEFAULT_MODEL, DEFAULT_PARSE_EFFORT, LLM, LLMError, Tool, inline_refs

T = TypeVar("T", bound=BaseModel)

SERVER_NAME = "crfix"
PROTOCOL_VERSION = "2025-06-18"
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
# Env vars removed from the child: an API key would silently switch Claude Code to per-token billing,
# and the nesting markers make a child launched from inside a Claude Code session behave like a subagent.
STRIPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT")
CALL_TIMEOUT = 1800  # seconds for one `claude -p` run; `--test-cmd` checks can take most of this
# How Claude Code reports that the subscription's usage cap is reached ("You've hit your session limit ·
# resets 7pm"). Such a call is waited out and retried rather than reported as a failed fix.
LIMIT_PATTERN = re.compile(r"hit your (session |weekly |usage )?limit|usage limit reached|rate.?limit", re.I)
LIMIT_WAIT = int(os.environ.get("CRFIX_LIMIT_WAIT", "900"))  # seconds between retries while capped
LIMIT_MAX_WAIT = int(os.environ.get("CRFIX_LIMIT_MAX_WAIT", str(8 * 3600)))  # then give up


# Transient service or network failures reported by Claude Code ("API Error: Can't reach the API",
# overloaded, 5xx). Retried a few times after a short wait instead of being recorded as a failed fix.
TRANSIENT_PATTERN = re.compile(r"can't reach|overloaded|api error: 5\d\d|econnreset|socket hang up|"
                               r"network error|timed? ?out", re.I)
TRANSIENT_WAIT = int(os.environ.get("CRFIX_TRANSIENT_WAIT", "60"))
TRANSIENT_RETRIES = 5


class UsageLimitError(LLMError):
    """The subscription's usage cap was hit; the call itself was not attempted."""


class TransientError(LLMError):
    """A service or network failure that is worth retrying."""


class ClaudeCodeLLM:
    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "high", claude_bin: str | None = None,
                 timeout: int = CALL_TIMEOUT, limit_wait: int = LIMIT_WAIT, limit_max_wait: int = LIMIT_MAX_WAIT,
                 log: Callable[[str], None] | None = None, parse_effort: str | None = DEFAULT_PARSE_EFFORT):
        self.claude_bin = claude_bin or shutil.which("claude")
        if not self.claude_bin:
            raise LLMError("`claude` (Claude Code) is not on PATH; install it and run `claude` once to log in")
        self.model = model
        self.effort = effort
        self.parse_effort = parse_effort or effort
        self.timeout = timeout
        self.limit_wait, self.limit_max_wait = limit_wait, limit_max_wait
        self.transient_wait = TRANSIENT_WAIT
        self.log = log or (lambda msg: print(f"[claude-code] {msg}", flush=True, file=__import__("sys").stderr))
        self.usage = dict.fromkeys(USAGE_KEYS, 0)
        self.cost_usd = 0.0  # Claude Code's own list-price estimate

    # -- public interface (matches llm.LLM) ----------------------------------

    def _waiting_out_limits(self, call: Callable[[], T]) -> T:
        waited, transient = 0, 0
        while True:
            try:
                return call()
            except TransientError as e:
                transient += 1
                if transient > TRANSIENT_RETRIES:
                    raise
                self.log(f"{e}; retry {transient}/{TRANSIENT_RETRIES} in {self.transient_wait}s")
                time.sleep(self.transient_wait)
            except UsageLimitError as e:
                if waited >= self.limit_max_wait:
                    raise
                self.log(f"{e}; waiting {self.limit_wait}s (waited {waited}s so far)")
                time.sleep(self.limit_wait)
                waited += self.limit_wait

    def parse(self, system: str, user: str, schema: type[T]) -> T:
        return self._waiting_out_limits(lambda: self._parse(system, user, schema))

    def _parse(self, system: str, user: str, schema: type[T]) -> T:
        args = ["--output-format", "json", "--json-schema", json.dumps(inline_refs(schema.model_json_schema()))]
        # One-shot call: nothing would read a cache entry back, and Claude Code writes 1-hour entries at 2x the
        # input price, so caching only doubles the cost of these calls.
        result = self._final(self._run(system, user, args, max_turns=4, effort=self.parse_effort, cache=False))
        output = result.get("structured_output")
        if output is None:
            raise LLMError(f"no structured output (subtype={result.get('subtype')})")
        try:
            return schema.model_validate(output)
        except ValidationError as e:
            raise LLMError(f"structured output does not match {schema.__name__}: {e}") from e

    def run_tools(self, *args, **kwargs):
        """See `_run_tools`. A run cut off by the usage cap is started again from scratch once it lifts."""
        return self._waiting_out_limits(lambda: self._run_tools(*args, **kwargs))

    def _run_tools(
        self,
        system: str,
        user: str,
        tools: list[Tool],
        submit_name: str,
        submit_schema: type[T],
        validate: Callable[[T], str | None] | None = None,
        max_turns: int = 30,
        on_event: Callable[[str, str], None] | None = None,
        max_input_tokens: int | None = None,
    ) -> T:
        """Like `LLM.run_tools`: run until the model submits something that passes `validate`.

        `max_turns` maps to Claude Code's `--max-turns`; `max_input_tokens` is enforced here from the
        streamed usage, by stopping the child process.
        """
        session = _ToolSession(tools, submit_name, submit_schema, validate, on_event)
        server = _McpServer(session)
        try:
            mcp_config = {"mcpServers": {SERVER_NAME: {"type": "http", "url": server.url}}}
            args = [
                "--output-format", "stream-json", "--verbose",
                "--mcp-config", json.dumps(mcp_config),
                "--allowedTools", f"mcp__{SERVER_NAME}__*",
            ]
            spent = 0
            proc = self._start(system, _with_tool_note(user, submit_name), args, max_turns)
            seen: set[str] = set()
            result: dict | None = None
            try:
                assert proc.stdout
                for line in proc.stdout:
                    event = _json_line(line)
                    if event is None:
                        continue
                    if event.get("type") == "assistant":
                        msg = event.get("message") or {}
                        # One API message streams as several events (one per content block) with the same id.
                        if msg.get("id") not in seen:
                            seen.add(msg.get("id"))
                            spent += self._add_usage(msg.get("usage") or {})
                    elif event.get("type") == "result":
                        result = event
                    if session.accepted is not None:
                        break  # Accepted: stop at once, like `LLM.run_tools` returning on acceptance.
                    if max_input_tokens is not None and spent >= max_input_tokens:
                        raise LLMError(f"no accepted {submit_name} within {max_input_tokens} input tokens")
            finally:
                tail = _stop(proc)
            if session.accepted is not None:
                return session.accepted
            if result is not None:
                self._final(result)  # surfaces refusals and API errors with their own message
                raise LLMError(f"no accepted {submit_name} (stop: {result.get('subtype')}, "
                               f"{result.get('num_turns')} turns)")
            raise LLMError(f"claude exited without a result (code {proc.returncode}): {tail}")
        finally:
            server.close()

    # -- process handling ----------------------------------------------------

    def _command(self, system: str, extra: list[str], max_turns: int, effort: str | None = None) -> list[str]:
        return [
            self.claude_bin, "-p",
            "--model", self.model,
            "--effort", effort or self.effort,
            "--system-prompt", system,
            "--tools", "",
            "--setting-sources", "",
            "--strict-mcp-config",
            "--no-session-persistence",
            "--max-turns", str(max_turns),
            *extra,
        ]

    def _env(self, cache: bool = True) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV}
        env.setdefault("MCP_TOOL_TIMEOUT", str(CALL_TIMEOUT * 1000))
        if not cache:
            env["DISABLE_PROMPT_CACHING"] = "1"
        return env

    def _run(self, system: str, user: str, extra: list[str], max_turns: int, effort: str | None = None,
             cache: bool = True) -> dict:
        with tempfile.TemporaryDirectory(prefix="crfix-claude-") as cwd:  # no project CLAUDE.md to pick up
            try:
                done = subprocess.run(self._command(system, extra, max_turns, effort), input=user,
                                      capture_output=True, text=True, cwd=cwd, env=self._env(cache),
                                      timeout=self.timeout)
            except subprocess.TimeoutExpired as e:
                raise LLMError(f"claude timed out after {self.timeout}s") from e
        result = _json_line(done.stdout.strip().splitlines()[-1] if done.stdout.strip() else "")
        if result is None:
            raise LLMError(f"claude exited without a result (code {done.returncode}): {done.stderr[-500:]}")
        self._add_usage(result.get("usage") or {})
        return result

    def _start(self, system: str, user: str, extra: list[str], max_turns: int) -> subprocess.Popen:
        cwd = tempfile.mkdtemp(prefix="crfix-claude-")
        # stderr goes to a file: an unread pipe would fill up and stall the child.
        stderr = open(os.path.join(cwd, "stderr.log"), "w+")
        proc = subprocess.Popen(self._command(system, extra, max_turns), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=stderr, text=True, cwd=cwd, env=self._env())
        timer = threading.Timer(self.timeout, lambda: proc.poll() is None and proc.kill())
        timer.daemon = True
        timer.start()
        proc._crfix = (cwd, stderr, timer)  # type: ignore[attr-defined]
        assert proc.stdin
        proc.stdin.write(user)
        proc.stdin.close()
        return proc

    def _add_usage(self, usage: dict) -> int:
        for key in USAGE_KEYS:
            self.usage[key] += usage.get(key, 0) or 0
        return sum(usage.get(k, 0) or 0 for k in USAGE_KEYS if k != "output_tokens")

    def _final(self, result: dict) -> dict:
        self.cost_usd += result.get("total_cost_usd") or 0.0
        if result.get("is_error") and LIMIT_PATTERN.search(str(result.get("result") or "")):
            raise UsageLimitError(f"usage cap: {str(result.get('result'))[:200]}")
        if result.get("is_error") and TRANSIENT_PATTERN.search(str(result.get("result") or "")):
            raise TransientError(f"transient: {str(result.get('result'))[:200]}")
        if result.get("stop_reason") == "refusal":
            raise LLMError(f"model declined the request: {result.get('result') or 'refusal'}")
        if result.get("is_error") and result.get("subtype") != "error_max_turns":
            raise LLMError(f"claude failed: {result.get('subtype')}: {str(result.get('result'))[:500]}")
        return result


class _ToolSession:
    """The tools of one `run_tools` call, as the MCP server sees them."""

    def __init__(self, tools, submit_name, submit_schema, validate, on_event):
        self.submit_name = submit_name
        self.submit_schema = submit_schema
        self.validate = validate
        self.on_event = on_event
        self.by_name = {t.name: t for t in tools}
        submit = Tool(submit_name, f"Submit your final answer. Call exactly once, when done. Input must match the "
                      f"{submit_schema.__name__} schema.", inline_refs(submit_schema.model_json_schema()),
                      lambda **_: "")
        self.specs = [{"name": t.name, "description": t.description, "inputSchema": t.input_schema}
                      for t in [*tools, submit]]
        self.accepted: BaseModel | None = None
        self.lock = threading.Lock()  # tool calls may arrive in parallel; `validate` records side state

    def call(self, name: str, args: Any) -> tuple[str, bool]:
        with self.lock:
            if self.accepted is not None:
                return "A submission was already accepted. Stop now.", True
            if name == self.submit_name:
                content, is_error = LLM._check_submission(args, self.submit_schema, self.validate)
                if not is_error:
                    self.accepted = self.submit_schema.model_validate(args)
                    content = "accepted. You are done; do not call any more tools."
                if self.on_event:
                    self.on_event("submit", "accepted" if not is_error else content)
                return content, is_error
            content, is_error = LLM._run_tool(self.by_name.get(name), args)
            if self.on_event:
                self.on_event(name, json.dumps(args)[:200])
            return content, is_error


class _McpServer:
    """Minimal MCP server over streamable HTTP (JSON responses only): initialize, tools/list, tools/call."""

    def __init__(self, session: _ToolSession):
        handler = type("Handler", (_Handler,), {"session": session})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class _Handler(BaseHTTPRequestHandler):
    session: _ToolSession

    def log_message(self, *_):  # keep the pipeline's stderr clean
        pass

    def do_GET(self):  # no server-initiated stream
        self.send_response(405)
        self.end_headers()

    def do_DELETE(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        except json.JSONDecodeError:
            return self._reply(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        if isinstance(body, list):
            replies = [r for r in (self._dispatch(m) for m in body) if r is not None]
            return self._reply(200, replies) if replies else self._reply(202, None)
        reply = self._dispatch(body)
        return self._reply(200, reply) if reply is not None else self._reply(202, None)

    def _dispatch(self, msg: Any) -> dict | None:
        if not isinstance(msg, dict) or "id" not in msg:
            return None  # notification (e.g. notifications/initialized) or a response to us
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": self.session.specs}
        elif method == "tools/call":
            text, is_error = self.session.call(params.get("name"), params.get("arguments"))
            result = {"content": [{"type": "text", "text": text}], "isError": is_error}
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": f"unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": msg["id"], "result": result}

    def _reply(self, status: int, payload: Any) -> None:
        data = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _with_tool_note(user: str, submit_name: str) -> str:
    # Claude Code exposes MCP tools as mcp__<server>__<tool>; the prompts name them without the prefix.
    return (f"{user}\n\nYour tools come from the `{SERVER_NAME}` server (shown as mcp__{SERVER_NAME}__<name>). "
            f"`{submit_name}` means mcp__{SERVER_NAME}__{submit_name}.")


def _json_line(line: str) -> dict | None:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _stop(proc: subprocess.Popen) -> str:
    """End the child (if still running), clean up, and return the tail of its stderr."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    cwd, stderr, timer = proc._crfix  # type: ignore[attr-defined]
    timer.cancel()
    stderr.seek(0)
    tail = stderr.read()[-500:]
    stderr.close()
    shutil.rmtree(cwd, ignore_errors=True)
    return tail

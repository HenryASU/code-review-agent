"""Thin wrapper over the Anthropic SDK: structured calls and a tool loop that ends in a typed submission."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

DEFAULT_MODEL = "claude-opus-5"
# Effort for the one-shot structured calls (intent contract, judge). The fix loop keeps `effort`; these two
# calls are short classification-style tasks where high effort mostly buys thinking tokens.
DEFAULT_PARSE_EFFORT = "medium"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[..., str]

    def spec(self) -> dict:
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}


def inline_refs(schema: dict) -> dict:
    """Pydantic emits $defs/$ref; inline them so tool schemas are self-contained."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].rsplit("/", 1)[-1]])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


class LLM:
    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "high", client: anthropic.Anthropic | None = None,
                 fallbacks: bool = True, parse_effort: str | None = DEFAULT_PARSE_EFFORT):
        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.parse_effort = parse_effort or effort
        self.fallbacks = fallbacks
        # input_tokens is uncached input only; cache writes and reads are billed differently.
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": 0}

    def _common(self, effort: str | None = None) -> dict:
        kw: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": effort or self.effort},
        }
        if self.fallbacks:
            kw["betas"] = [FALLBACK_BETA]
            kw["fallbacks"] = "default"
        return kw

    def _track(self, response) -> None:
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            raise LLMError(f"model declined the request: {getattr(details, 'explanation', None) or 'refusal'}")
        for key in self.usage:
            self.usage[key] += getattr(response.usage, key, 0) or 0

    def parse(self, system: str, user: str, schema: type[T]) -> T:
        response = self.client.beta.messages.parse(
            **self._common(self.parse_effort),
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=schema,
        )
        self._track(response)
        if response.parsed_output is None:
            raise LLMError(f"no structured output (stop_reason={response.stop_reason})")
        return response.parsed_output

    def run_tools(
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
        """Run a tool loop until the model calls `submit_name` with an input that validates.

        `validate` returns an error message to send back to the model (it then revises),
        or None to accept. `max_input_tokens` caps the input this one loop may consume (cached or not),
        so a loop that keeps failing a check stops early instead of resending a growing history.
        """
        submit = Tool(
            name=submit_name,
            description=f"Submit your final answer. Call exactly once, when done. Input must match the {submit_schema.__name__} schema.",
            input_schema=inline_refs(submit_schema.model_json_schema()),
            handler=lambda **_: "",
        )
        by_name = {t.name: t for t in tools}
        specs = [t.spec() for t in tools] + [submit.spec()]
        messages: list[dict] = [{"role": "user", "content": user}]
        nudges = 0
        spent_input = 0

        for _ in range(max_turns):
            if max_input_tokens is not None and spent_input >= max_input_tokens:
                raise LLMError(f"no accepted {submit_name} within {max_input_tokens} input tokens")
            # Automatic prompt caching: each turn resends the whole history, so cache its prefix.
            response = self.client.beta.messages.create(
                **self._common(), system=system, tools=specs, messages=messages,
                cache_control={"type": "ephemeral"})
            self._track(response)
            u = response.usage
            spent_input += sum(getattr(u, k, 0) or 0 for k in
                               ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            messages.append({"role": "assistant", "content": response.content})

            calls = [b for b in response.content if b.type == "tool_use"]
            if not calls:
                nudges += 1
                if nudges > 2:
                    raise LLMError(f"model stopped without calling {submit_name} (stop_reason={response.stop_reason})")
                messages.append({"role": "user", "content": f"Continue. When you are done, call {submit_name}."})
                continue

            results = []
            for call in calls:
                if call.name == submit_name:
                    content, is_error = self._check_submission(call.input, submit_schema, validate)
                    if on_event:
                        on_event("submit", "accepted" if not is_error else content)
                    if not is_error:
                        # Return at once: `validate` may record side state (the diff, check results) for the
                        # plan it last saw, so a later submission in the same turn must not run after this one.
                        return submit_schema.model_validate(call.input)
                else:
                    content, is_error = self._run_tool(by_name.get(call.name), call.input)
                    if on_event:
                        on_event(call.name, json.dumps(call.input)[:200])
                results.append({"type": "tool_result", "tool_use_id": call.id, "content": content, "is_error": is_error})
            # All results for one assistant turn go back in a single user message.
            messages.append({"role": "user", "content": results})

        raise LLMError(f"no accepted {submit_name} after {max_turns} turns")

    @staticmethod
    def _run_tool(tool: Tool | None, args: Any) -> tuple[str, bool]:
        if tool is None:
            return "unknown tool", True
        if not isinstance(args, dict):
            return "tool input must be a JSON object", True
        try:
            return tool.handler(**args) or "(no results)", False
        except TypeError as e:
            return f"bad arguments: {e}", True
        except (OSError, ValueError, KeyError) as e:
            return f"{type(e).__name__}: {e}", True

    @staticmethod
    def _check_submission(args: Any, schema: type[T], validate) -> tuple[str, bool]:
        try:
            obj = schema.model_validate(args)
        except ValidationError as e:
            return f"Submission does not match schema:\n{e}", True
        try:
            problem = validate(obj) if validate else None
        except (OSError, ValueError) as e:
            # A check that cannot run is reported to the model like a failed one (CLAUDE.md), not raised.
            return f"Submission could not be checked — revise and resubmit:\n{type(e).__name__}: {e}", True
        if problem:
            return f"Submission rejected — revise and resubmit:\n{problem}", True
        return "accepted", False


BACKENDS = ("api", "claude-code")


def make_llm(backend: str = "api", model: str = DEFAULT_MODEL, effort: str = "high",
             parse_effort: str | None = DEFAULT_PARSE_EFFORT):
    """`api` calls the Messages API (needs ANTHROPIC_API_KEY); `claude-code` runs `claude -p` on a subscription.

    `effort` applies to the fix loop, `parse_effort` to the one-shot intent and judge calls (None: same as effort)."""
    if backend == "claude-code":
        from .claude_code import ClaudeCodeLLM

        return ClaudeCodeLLM(model=model, effort=effort, parse_effort=parse_effort)
    if backend != "api":
        raise ValueError(f"unknown backend {backend!r}; choose from {BACKENDS}")
    return LLM(model=model, effort=effort, parse_effort=parse_effort)

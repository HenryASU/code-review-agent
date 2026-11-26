"""Turn a Claude Code session log (.jsonl) into a readable Markdown trace.

Keeps: user prompts, Claude's replies, every tool call (with its command/path) and a
shortened tool result. Drops: internal bookkeeping records and hidden reasoning.
Usage: python export_trace.py SESSION.jsonl OUT.md
"""

import json
import re
import sys
from pathlib import Path

RESULT_LIMIT = 1200
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)


def short(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + f"\n… [{len(text) - limit} more characters cut]"


def tool_input(name: str, inp: dict) -> str:
    if name == "Bash":
        desc = inp.get("description", "")
        return (f"_{desc}_\n\n" if desc else "") + "```bash\n" + inp.get("command", "") + "\n```"
    if name in ("Read", "Write", "Edit"):
        extra = ""
        if name == "Edit":
            extra = "\n\n```diff\n" + "\n".join("- " + l for l in inp.get("old_string", "").splitlines()[:15]) + "\n" + \
                    "\n".join("+ " + l for l in inp.get("new_string", "").splitlines()[:15]) + "\n```"
        if name == "Write":
            extra = f" ({len(inp.get('content', ''))} characters)"
        return f"`{inp.get('file_path', '')}`" + extra
    return "```json\n" + short(json.dumps(inp, ensure_ascii=False, indent=1), 800) + "\n```"


def result_text(content) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for c in content or []:
        if c.get("type") == "text":
            parts.append(c["text"])
        elif c.get("type") == "image":
            parts.append("[image]")
        elif c.get("type") == "document":
            parts.append("[document]")
    return "\n".join(parts)


def main() -> None:
    src, out = Path(sys.argv[1]), Path(sys.argv[2])
    lines = ["# AI-assistance trace: crfix project session", "",
             "Exported from the Claude Code session log. Shows every prompt from the user, every reply from",
             "Claude, and every tool call Claude made (commands, files read or written), with tool output",
             f"shortened to {RESULT_LIMIT} characters. Hidden model reasoning and internal bookkeeping are left out.",
             ""]
    n_user = n_tool = 0
    records = []
    for raw in src.read_text().splitlines():
        try:
            records.append(json.loads(raw))
        except json.JSONDecodeError:
            pass
    human = set()
    for r in records:
        m = (r.get("message") or {}).get("content")
        if r.get("type") == "user" and (r.get("origin") or {}).get("kind") == "human":
            if isinstance(m, str):
                human.add(REMINDER.sub("", m).strip())
            else:
                human.update(REMINDER.sub("", c.get("text", "")).strip() for c in m or [] if c.get("type") == "text")
    seen_mid = set()
    for raw in src.read_text().splitlines():
        try:
            r = json.loads(raw)
        except json.JSONDecodeError:
            continue
        t, ts = r.get("type"), (r.get("timestamp") or "")[:16].replace("T", " ")
        if t == "queue-operation" and r.get("operation") == "enqueue":
            text = REMINDER.sub("", r.get("content") or "").strip()
            if text and text not in human and text not in seen_mid and not text.startswith("<"):
                seen_mid.add(text)
                n_user += 1
                lines += ["---", f"## User, sent while Claude was working ({ts} UTC)", "", text, ""]
            continue
        msg = r.get("message") or {}
        content = msg.get("content")
        if t == "user":
            if isinstance(content, str):
                text = REMINDER.sub("", content).strip()
                if text and r.get("origin", {}).get("kind") == "human":
                    n_user += 1
                    lines += [f"---", f"## User ({ts} UTC)", "", text, ""]
                continue
            for c in content or []:
                if c.get("type") == "tool_result":
                    body = REMINDER.sub("", result_text(c.get("content"))).strip()
                    label = "Tool error" if c.get("is_error") else "Tool result"
                    lines += [f"<details><summary>{label}</summary>", "", "```", short(body, RESULT_LIMIT), "```",
                              "", "</details>", ""]
                elif c.get("type") == "text" and r.get("origin", {}).get("kind") == "human":
                    text = REMINDER.sub("", c["text"]).strip()
                    if text:
                        n_user += 1
                        lines += [f"---", f"## User ({ts} UTC)", "", text, ""]
                elif c.get("type") == "image" and r.get("origin", {}).get("kind") == "human":
                    lines += ["_[user attached an image]_", ""]
        elif t == "assistant":
            for c in content or []:
                if c.get("type") == "text" and c["text"].strip():
                    lines += [f"**Claude** ({ts} UTC):", "", c["text"].strip(), ""]
                elif c.get("type") == "tool_use":
                    n_tool += 1
                    lines += [f"**Tool call: {c['name']}**", "", tool_input(c["name"], c.get("input") or {}), ""]
    lines.insert(5, f"Totals: {n_user} user messages, {n_tool} tool calls.\n")
    out.write_text("\n".join(lines))
    print(n_user, n_tool, out.stat().st_size)


if __name__ == "__main__":
    main()

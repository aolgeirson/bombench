"""Provider-neutral LLM layer.

Internal message format (BaseAgent.history):
  {"role": "user" | "assistant", "content": [part, ...]}
  part: {"type": "text", "text": str}
      | {"type": "pdf", "path": str}                                   (user only)
      | {"type": "tool_call", "id": str, "name": str, "args": dict}    (assistant only)
      | {"type": "tool_result", "tool_call_id": str, "content": str}   (user only)
Tools use the Anthropic-native shape: {"name", "description", "input_schema"}.
"""
from __future__ import annotations

import base64
import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass
class Completion:
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)  # input_tokens / output_tokens


class Provider(ABC):
    @abstractmethod
    def complete(self, *, system: str, messages: list[dict],
                 tools: list[dict] | None = None) -> Completion: ...


def _pdf_base64(path: str) -> str:
    return base64.standard_b64encode(Path(path).read_bytes()).decode()


def to_anthropic_messages(messages: list[dict]) -> list[dict]:
    out = []
    for msg in messages:
        content = []
        for part in msg["content"]:
            if part["type"] == "text":
                content.append({"type": "text", "text": part["text"]})
            elif part["type"] == "pdf":
                content.append({"type": "document", "source": {
                    "type": "base64", "media_type": "application/pdf",
                    "data": _pdf_base64(part["path"])}})
            elif part["type"] == "tool_call":
                content.append({"type": "tool_use", "id": part["id"],
                                "name": part["name"], "input": part["args"]})
            elif part["type"] == "tool_result":
                content.append({"type": "tool_result", "tool_use_id": part["tool_call_id"],
                                "content": part["content"]})
        out.append({"role": msg["role"], "content": content})
    return out


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for msg in messages:
        if msg["role"] == "assistant":
            text = "".join(p["text"] for p in msg["content"] if p["type"] == "text")
            calls = [{"id": p["id"], "type": "function",
                      "function": {"name": p["name"], "arguments": json.dumps(p["args"])}}
                     for p in msg["content"] if p["type"] == "tool_call"]
            entry: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                entry["tool_calls"] = calls
            out.append(entry)
        else:  # user: tool results become role="tool" messages, the rest one user message
            # Internal user messages are never mixed (tool_results + text/pdf),
            # so emitting all tool messages before the user message preserves order.
            for part in msg["content"]:
                if part["type"] == "tool_result":
                    out.append({"role": "tool", "tool_call_id": part["tool_call_id"],
                                "content": part["content"]})
            content = []
            for part in msg["content"]:
                if part["type"] == "text":
                    content.append({"type": "text", "text": part["text"]})
                elif part["type"] == "pdf":
                    content.append({"type": "file", "file": {
                        "filename": Path(part["path"]).name,
                        "file_data": f"data:application/pdf;base64,{_pdf_base64(part['path'])}"}})
            if content:
                out.append({"role": "user", "content": content})
    return out


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": t["name"], "description": t["description"],
        "parameters": t["input_schema"]}} for t in tools]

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

from bombench.errors import InfrastructureError


class ProviderError(InfrastructureError):
    """Persistent LLM API failure after the SDK exhausts its built-in retries."""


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
    reasoning: str | None = None  # chain-of-thought, when the model/provider exposes it


class Provider(ABC):
    @abstractmethod
    def complete(
        self, *, system: str, messages: list[dict], tools: list[dict] | None = None
    ) -> Completion: ...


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
                content.append(
                    {
                        "type": "document",
                        "source": {
                            "type": "base64",
                            "media_type": "application/pdf",
                            "data": _pdf_base64(part["path"]),
                        },
                    }
                )
            elif part["type"] == "tool_call":
                content.append(
                    {
                        "type": "tool_use",
                        "id": part["id"],
                        "name": part["name"],
                        "input": part["args"],
                    }
                )
            elif part["type"] == "tool_result":
                content.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": part["tool_call_id"],
                        "content": part["content"],
                    }
                )
        out.append({"role": msg["role"], "content": content})
    return out


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for msg in messages:
        if msg["role"] == "assistant":
            text = "".join(p["text"] for p in msg["content"] if p["type"] == "text")
            calls = [
                {
                    "id": p["id"],
                    "type": "function",
                    "function": {"name": p["name"], "arguments": json.dumps(p["args"])},
                }
                for p in msg["content"]
                if p["type"] == "tool_call"
            ]
            entry: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                entry["tool_calls"] = calls
            out.append(entry)
        else:  # user: tool results become role="tool" messages, the rest one user message
            # Internal user messages put tool_result parts before any text/pdf
            # parts, so emitting all tool messages first preserves order.
            for part in msg["content"]:
                if part["type"] == "tool_result":
                    out.append(
                        {
                            "role": "tool",
                            "tool_call_id": part["tool_call_id"],
                            "content": part["content"],
                        }
                    )
            content = []
            for part in msg["content"]:
                if part["type"] == "text":
                    content.append({"type": "text", "text": part["text"]})
                elif part["type"] == "pdf":
                    content.append(
                        {
                            "type": "file",
                            "file": {
                                "filename": Path(part["path"]).name,
                                "file_data": f"data:application/pdf;base64,{_pdf_base64(part['path'])}",
                            },
                        }
                    )
            if content:
                out.append({"role": "user", "content": content})
    return out


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["input_schema"],
            },
        }
        for t in tools
    ]


def _usage(usage: Any, in_field: str, out_field: str) -> dict[str, Any]:
    # AI: token telemetry is best-effort. OpenRouter may return usage=None (or leave
    # its integer fields null) for some routes/models or on a mid-generation error
    # row; a missing token count must never abort a scored run, so coerce to 0.
    result: dict[str, Any] = {
        "input_tokens": getattr(usage, in_field, None) or 0,
        "output_tokens": getattr(usage, out_field, None) or 0,
    }
    # AI: OpenRouter reports the dollar cost of the call on `usage.cost`; absent on
    # Anthropic-direct, so only record it when the provider exposes it.
    cost = getattr(usage, "cost", None)
    if cost is not None:
        result["cost"] = cost
    return result


class OpenRouterProvider(Provider):
    """Default route: any model via OpenRouter's OpenAI-compatible API."""

    def __init__(self, model: str, api_key: str | None = None, max_retries: int = 4):
        from openai import OpenAI

        self.model = model
        self.client = OpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=api_key or os.environ["OPENROUTER_API_KEY"],
            max_retries=max_retries,
        )

    def complete(self, *, system, messages, tools=None) -> Completion:
        import openai

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": to_openai_messages(system, messages),
        }
        if tools:
            kwargs["tools"] = to_openai_tools(tools)
        try:
            resp = self.client.chat.completions.create(**kwargs)
        except (
            openai.RateLimitError,
            openai.APIConnectionError,
            openai.APITimeoutError,
            openai.InternalServerError,
            openai.APIError,
        ) as exc:
            raise ProviderError(
                f"OpenRouter LLM call failed after retries: {exc}"
            ) from exc
        msg = resp.choices[0].message
        calls = [
            ToolCall(
                id=c.id, name=c.function.name, args=json.loads(c.function.arguments)
            )
            for c in (msg.tool_calls or [])
        ]
        # AI: OpenRouter surfaces reasoning tokens in a non-standard `reasoning`
        # field on the message; absent for non-reasoning models.
        reasoning = getattr(msg, "reasoning", None) or None
        return Completion(
            text=msg.content,
            tool_calls=calls,
            reasoning=reasoning,
            usage=_usage(resp.usage, "prompt_tokens", "completion_tokens"),
        )


class AnthropicProvider(Provider):
    """Side route: Anthropic SDK direct (no OpenRouter fee on frontier models)."""

    def __init__(self, model: str, api_key: str | None = None, max_retries: int = 4):
        import anthropic

        self.model = model
        self.client = anthropic.Anthropic(
            api_key=api_key,  # env ANTHROPIC_API_KEY fallback
            max_retries=max_retries,
        )

    def complete(self, *, system, messages, tools=None) -> Completion:
        import anthropic

        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 4096,
            "system": system,
            "messages": to_anthropic_messages(messages),
        }
        if tools:
            kwargs["tools"] = tools  # already Anthropic-native
        try:
            resp = self.client.messages.create(**kwargs)
        except (
            anthropic.RateLimitError,
            anthropic.APIConnectionError,
            anthropic.APITimeoutError,
            anthropic.InternalServerError,
            anthropic.OverloadedError,
            anthropic.APIError,
        ) as exc:
            raise ProviderError(
                f"Anthropic LLM call failed after retries: {exc}"
            ) from exc
        text = "".join(b.text for b in resp.content if b.type == "text")
        calls = [
            ToolCall(id=b.id, name=b.name, args=b.input)
            for b in resp.content
            if b.type == "tool_use"
        ]
        # AI: extended-thinking output arrives as `thinking` content blocks.
        reasoning = "".join(b.thinking for b in resp.content if b.type == "thinking")
        return Completion(
            text=text or None,
            tool_calls=calls,
            reasoning=reasoning or None,
            usage=_usage(resp.usage, "input_tokens", "output_tokens"),
        )


def make_provider(provider: str, model: str) -> Provider:
    if provider == "openrouter":
        return OpenRouterProvider(model)
    if provider == "anthropic":
        return AnthropicProvider(model)
    raise ValueError(f"unknown provider: {provider}")

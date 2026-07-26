import json

import httpx
import openai
import pytest

from bombench.providers import (Completion, OpenRouterProvider, ProviderError,
                                ToolCall, make_provider, to_anthropic_messages,
                                to_openai_messages, to_openai_tools)


def test_anthropic_tool_call_and_result():
    messages = [
        {"role": "assistant", "content": [
            {"type": "tool_call", "id": "c1", "name": "act",
             "args": {"module_id": 1, "command": "cut 3"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_call_id": "c1", "content": '{"result": "success"}'}]},
    ]
    out = to_anthropic_messages(messages)
    assert out[0] == {"role": "assistant", "content": [
        {"type": "tool_use", "id": "c1", "name": "act",
         "input": {"module_id": 1, "command": "cut 3"}}]}
    assert out[1]["content"][0]["type"] == "tool_result"
    assert out[1]["content"][0]["tool_use_id"] == "c1"


def test_anthropic_pdf_becomes_document_block(tmp_path):
    pdf = tmp_path / "manual.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    out = to_anthropic_messages([{"role": "user", "content": [
        {"type": "pdf", "path": str(pdf)}, {"type": "text", "text": "hello"}]}])
    doc = out[0]["content"][0]
    assert doc["type"] == "document" and doc["source"]["media_type"] == "application/pdf"
    assert out[0]["content"][1] == {"type": "text", "text": "hello"}


def test_openai_tool_call_and_result_roles():
    messages = [
        {"role": "assistant", "content": [
            {"type": "text", "text": "cutting now"},
            {"type": "tool_call", "id": "c1", "name": "act",
             "args": {"module_id": 1, "command": "cut 3"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_call_id": "c1", "content": '{"result": "success"}'}]},
    ]
    out = to_openai_messages("SYSTEM", messages)
    assert out[0] == {"role": "system", "content": "SYSTEM"}
    assert out[1]["role"] == "assistant" and out[1]["content"] == "cutting now"
    assert json.loads(out[1]["tool_calls"][0]["function"]["arguments"]) == {
        "module_id": 1, "command": "cut 3"}
    assert out[2] == {"role": "tool", "tool_call_id": "c1", "content": '{"result": "success"}'}


def test_openai_tools_wrap_schema():
    tools = [{"name": "observe", "description": "look",
              "input_schema": {"type": "object", "properties": {}}}]
    assert to_openai_tools(tools) == [{"type": "function", "function": {
        "name": "observe", "description": "look",
        "parameters": {"type": "object", "properties": {}}}}]


def test_fake_provider_replays_and_records():
    from tests.fake_provider import FakeProvider
    fake = FakeProvider([Completion(text="hi", tool_calls=[ToolCall("c1", "observe", {})])])
    completion = fake.complete(system="S", messages=[], tools=None)
    assert completion.text == "hi" and completion.tool_calls[0].name == "observe"
    assert fake.calls[0]["system"] == "S"


def test_openai_assistant_tool_calls_only_has_none_content():
    messages = [{"role": "assistant", "content": [
        {"type": "tool_call", "id": "c1", "name": "observe", "args": {}}]}]
    out = to_openai_messages("S", messages)
    assert out[1]["content"] is None and out[1]["tool_calls"][0]["id"] == "c1"


def test_openai_multiple_tool_results_split():
    messages = [{"role": "user", "content": [
        {"type": "tool_result", "tool_call_id": "c1", "content": "a"},
        {"type": "tool_result", "tool_call_id": "c2", "content": "b"}]}]
    out = to_openai_messages("S", messages)
    assert [m["role"] for m in out[1:]] == ["tool", "tool"]
    assert [m["tool_call_id"] for m in out[1:]] == ["c1", "c2"]


def test_openai_pdf_becomes_file_part(tmp_path):
    pdf = tmp_path / "manual.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    out = to_openai_messages("S", [{"role": "user", "content": [
        {"type": "pdf", "path": str(pdf)}, {"type": "text", "text": "hi"}]}])
    part = out[1]["content"][0]
    assert part["type"] == "file" and part["file"]["filename"] == "manual.pdf"
    assert part["file"]["file_data"].startswith("data:application/pdf;base64,")


def test_anthropic_text_only_round_trip():
    out = to_anthropic_messages([{"role": "user", "content": [
        {"type": "text", "text": "hello"}]}])
    assert out == [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]


def test_make_provider_rejects_unknown():
    with pytest.raises(ValueError, match="unknown provider"):
        make_provider("watson", "elementary-1")


def _rate_limit_error() -> openai.RateLimitError:
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    resp = httpx.Response(429, request=req)
    return openai.RateLimitError("rate limited", response=resp, body=None)


def _ok_body() -> dict:
    return {"id": "x", "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop",
                          "message": {"role": "assistant", "content": "ok",
                                      "tool_calls": None}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


def _mount_transport(provider, handler) -> dict:
    """Replace the provider's httpx transport so the real SDK retry loop runs."""
    import httpx
    calls = {"n": 0}

    def wrapped(request):
        calls["n"] += 1
        return handler(request)

    provider.client._client = httpx.Client(transport=httpx.MockTransport(wrapped))
    return calls


def test_provider_error_subclasses_infrastructure():
    from bombench.errors import InfrastructureError
    assert issubclass(ProviderError, InfrastructureError)


def test_provider_max_retries_configured():
    provider = OpenRouterProvider(model="test", api_key="fake", max_retries=4)
    assert provider.client.max_retries == 4


def test_provider_error_on_persistent_failure(monkeypatch):
    provider = OpenRouterProvider(model="test", api_key="fake", max_retries=1)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    def always_429(request):
        return httpx.Response(429, text="rate limited", request=request)

    calls = _mount_transport(provider, always_429)

    with pytest.raises(ProviderError):
        provider.complete(system="S", messages=[{"role": "user", "content": [
            {"type": "text", "text": "hi"}]}])
    assert calls["n"] == 2  # initial attempt + 1 retry


def test_openrouter_captures_reasoning():
    provider = OpenRouterProvider(model="test", api_key="fake", max_retries=1)
    body = _ok_body()
    body["choices"][0]["message"]["reasoning"] = "thinking step by step"

    _mount_transport(provider, lambda request: httpx.Response(200, json=body, request=request))

    completion = provider.complete(system="S", messages=[{"role": "user", "content": [
        {"type": "text", "text": "hi"}]}])
    assert completion.reasoning == "thinking step by step"


def test_openrouter_reasoning_absent_is_none():
    provider = OpenRouterProvider(model="test", api_key="fake", max_retries=1)

    _mount_transport(provider, lambda request: httpx.Response(200, json=_ok_body(), request=request))

    completion = provider.complete(system="S", messages=[{"role": "user", "content": [
        {"type": "text", "text": "hi"}]}])
    assert completion.reasoning is None


def test_openrouter_null_usage_coerced_to_zero():
    # AI: OpenRouter can return usage=null for some routes/models; token telemetry
    # going missing must not abort the run.
    provider = OpenRouterProvider(model="test", api_key="fake", max_retries=1)
    body = _ok_body()
    body["usage"] = None

    _mount_transport(provider, lambda request: httpx.Response(200, json=body, request=request))

    completion = provider.complete(system="S", messages=[{"role": "user", "content": [
        {"type": "text", "text": "hi"}]}])
    assert completion.usage == {"input_tokens": 0, "output_tokens": 0}


def test_openrouter_null_usage_fields_coerced_to_zero():
    provider = OpenRouterProvider(model="test", api_key="fake", max_retries=1)
    body = _ok_body()
    body["usage"] = {"prompt_tokens": None, "completion_tokens": None}

    _mount_transport(provider, lambda request: httpx.Response(200, json=body, request=request))

    completion = provider.complete(system="S", messages=[{"role": "user", "content": [
        {"type": "text", "text": "hi"}]}])
    assert completion.usage == {"input_tokens": 0, "output_tokens": 0}


def test_provider_retries_then_succeeds(monkeypatch):
    provider = OpenRouterProvider(model="test", api_key="fake", max_retries=3)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    def fail_twice_then_200(request):
        if fail_twice_then_200.n < 2:
            fail_twice_then_200.n += 1
            return httpx.Response(429, text="rate limited", request=request)
        return httpx.Response(200, json=_ok_body(), request=request)
    fail_twice_then_200.n = 0

    calls = _mount_transport(provider, fail_twice_then_200)

    completion = provider.complete(system="S", messages=[{"role": "user", "content": [
        {"type": "text", "text": "hi"}]}])
    assert completion.text == "ok"
    assert calls["n"] == 3  # two failures + one success

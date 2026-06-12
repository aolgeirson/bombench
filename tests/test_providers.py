import json

from bombench.providers import (Completion, ToolCall, to_anthropic_messages,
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

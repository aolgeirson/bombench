from pathlib import Path

from bombench.agents import ExpertAgent
from bombench.events import EventLog
from bombench.prompts import EXPERT_SYSTEM
from bombench.providers import Completion
from tests.fake_provider import FakeProvider


def make_expert(tmp_path, completions, manual: Path | None = None):
    log = EventLog(tmp_path / "events.jsonl")
    provider = FakeProvider(completions)
    return ExpertAgent("expert", provider, EXPERT_SYSTEM, log, manual_pdf=manual), provider, log


def test_respond_returns_text_and_grows_history(tmp_path):
    expert, provider, log = make_expert(
        tmp_path, [Completion(text="Cut the third wire.", usage={"input_tokens": 10, "output_tokens": 5})])
    reply = expert.respond("Four wires: red blue yellow blue.", round=1)
    assert reply == "Cut the third wire."
    assert [m["role"] for m in expert.history] == ["user", "assistant"]
    log.close()
    events = EventLog.read(tmp_path / "events.jsonl")
    assert events[0].type == "llm_call"
    assert events[0].data == {"agent": "expert", "reasoning": None,
                              "response": "Cut the third wire.",
                              "usage": {"input_tokens": 10, "output_tokens": 5}}


def test_llm_call_records_reasoning(tmp_path):
    expert, provider, log = make_expert(
        tmp_path, [Completion(text="Cut the third wire.", reasoning="wire 3 is the third.",
                              usage={"input_tokens": 10, "output_tokens": 5})])
    expert.respond("Four wires.", round=1)
    log.close()
    events = EventLog.read(tmp_path / "events.jsonl")
    assert events[0].data["reasoning"] == "wire 3 is the third."
    assert events[0].data["response"] == "Cut the third wire."


def test_manual_pdf_attached_exactly_once(tmp_path):
    pdf = tmp_path / "manual.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    expert, provider, log = make_expert(
        tmp_path, [Completion(text="a"), Completion(text="b")], manual=pdf)
    expert.respond("first", round=1)
    expert.respond("second", round=2)
    first_parts = [p["type"] for p in expert.history[0]["content"]]
    third_parts = [p["type"] for p in expert.history[2]["content"]]
    assert first_parts == ["pdf", "text"]
    assert third_parts == ["text"]
    log.close()

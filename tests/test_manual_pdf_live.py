"""Live OpenRouter PDF-input verification (skipped by default).

Gated on BOMBENCH_LIVE_LLM=1 and the presence of assets/manual.pdf. Validates
that OpenRouter accepts the PDF `file` attachment produced by
`providers.to_openai_messages` and returns a non-empty completion. Does NOT
assert the content is correct.
"""
import os
from pathlib import Path

import pytest

PDF_PATH = Path("assets/manual.pdf")


@pytest.mark.skipif(
    os.environ.get("BOMBENCH_LIVE_LLM") != "1",
    reason="set BOMBENCH_LIVE_LLM=1 to run the live OpenRouter PDF test",
)
@pytest.mark.skipif(
    not PDF_PATH.exists(),
    reason=f"{PDF_PATH} not present; drop the official KTANE manual there",
)
def test_openrouter_accepts_pdf_input():
    from bombench.providers import OpenRouterProvider

    model = os.environ.get("BOMBENCH_SMOKE_MODEL", "openai/gpt-4o-mini")
    provider = OpenRouterProvider(model=model)

    messages = [
        {"role": "user", "content": [
            {"type": "pdf", "path": str(PDF_PATH)},
            {"type": "text", "text": "What is the first step listed on page 1?"},
        ]},
    ]
    completion = provider.complete(
        system="You are a bomb defusal expert.", messages=messages)

    assert completion.text or completion.tool_calls, "empty completion"

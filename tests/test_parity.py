"""Outputs recorded from the code before the LangChain refactor must not change."""
import json
from pathlib import Path

import pytest

from expense_agent import prompts
from expense_agent.cards import blocks_for, for_model
from expense_agent.claim_agent import compact_context, summarise
from expense_agent.extraction import parse_extraction

GOLDEN = json.loads((Path(__file__).parent / "golden" / "pre_refactor.json").read_text())


@pytest.mark.parametrize("case", GOLDEN["extraction"], ids=lambda c: c["name"])
def test_extraction(case):
    if isinstance(case["expected"], dict) and "raises" not in case["expected"]:
        assert parse_extraction(case["content"]) == case["expected"]
    else:
        with pytest.raises((ValueError, AttributeError)):
            parse_extraction(case["content"])


@pytest.mark.parametrize("case", GOLDEN["chat"], ids=lambda c: c["tool"])
def test_cards(case):
    assert blocks_for(case["tool"], case["result"]) == case["blocks"]
    assert for_model(case["tool"], case["result"]) == case["for_model"]


@pytest.mark.parametrize("case", GOLDEN["summaries"], ids=lambda c: c["tool"])
def test_timeline_text(case):
    assert summarise(case["tool"], case["result"]) == case["expected"]


def test_context_and_prompts():
    assert compact_context(GOLDEN["compact_context"]["input"]) == GOLDEN["compact_context"]["expected"]
    assert GOLDEN["prompts"]["extraction"] == prompts.EXTRACTION_PROMPT
    assert GOLDEN["prompts"]["claim"] == prompts.CLAIM_PROMPT
    assert prompts.CHAT_PROMPT.startswith(GOLDEN["prompts"]["chat"])  # rules were only added

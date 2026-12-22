import json

import pytest

from expense_agent.claim_agent import FROM_BILL, READY_SUMMARY, prepare_claim
from expense_agent.errors import ModelUnavailable, ToolsUnavailable
from expense_agent.tracing import Trace

from .conftest import calls, says

EXTRACTION = {"fields": {"amount": {"value": 300}, "vendor_name": {"value": "Shiv Shakti"}}, "line_items": []}
CONTEXT = {"ok": True, "expense_types": [], "employee": {"name": "Asha"}}
READY = {"ok": True, "ready": True, "issues": []}
NOT_READY = {"ok": True, "ready": False, "issues": [{"field": "branch_id"}]}
VALIDATE = ("validate_expense_claim", {"expense_type": "Water"})


@pytest.fixture
def prepare(groq, opera, sleeps):
    opera.results = {"get_expense_context": CONTEXT, "validate_expense_claim": READY}

    async def run():
        run.events, run.trace = [], Trace()

        async def emit(event):
            run.events.append(event)
        return await prepare_claim("run-1", EXTRACTION, run.trace, emit)
    return run


async def test_stops_as_soon_as_the_draft_is_ready(prepare, groq, opera):
    groq.replies = [calls(VALIDATE)]
    assert await prepare() == READY_SUMMARY
    assert len(groq.requests) == 1
    assert opera.called[-1] == ("validate_expense_claim", {"expense_type": "Water", "run_id": "run-1"})
    assert [(e["key"], e["status"]) for e in prepare.events] == [
        ("context", "running"), ("context", "done"), ("tool-2", "running"), ("tool-2", "done")]
    assert [s["kind"] for s in prepare.trace] == ["tool", "model", "tool"]


async def test_request_sent_to_the_model(prepare, groq):
    groq.replies = [calls(VALIDATE)]
    await prepare()
    sent = groq.requests[0]
    assert (sent["model"], sent["reasoning_effort"]) == ("openai/gpt-oss-120b", "low")
    assert sent["temperature"] < 0.001
    assert 1024 in (sent.get("max_tokens"), sent.get("max_completion_tokens"))
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in sent["tools"]}
    assert set(tools) == {"search_branches", "search_vendors", "validate_expense_claim"}
    assert not {"run_id", *FROM_BILL} & set(tools["validate_expense_claim"]["properties"])
    assert tools["search_branches"]["required"] == ["query"]


async def test_model_cannot_set_bill_values_or_another_run(prepare, groq, opera):
    groq.replies = [calls(("validate_expense_claim", {"amount": 9999, "run_id": "other", "expense_type": "Water"}))]
    await prepare()
    assert opera.called[-1][1] == {"expense_type": "Water", "run_id": "run-1"}


async def test_model_is_told_to_validate_before_finishing(prepare, groq):
    groq.replies = [says("All done"), calls(VALIDATE)]
    assert await prepare() == READY_SUMMARY
    assert groq.requests[1]["messages"][-1]["content"] == "Call validate_expense_claim before finishing."


async def test_closing_note_when_something_is_missing(prepare, groq, opera):
    opera.results["validate_expense_claim"] = NOT_READY
    groq.replies = [calls(VALIDATE), says("Please pick a **branch**.")]
    assert await prepare() == "Please pick a branch."


async def test_model_failure_after_validation_keeps_the_draft(prepare, groq, opera):
    opera.results["validate_expense_claim"] = NOT_READY
    groq.replies = [calls(VALIDATE), 503]
    assert await prepare() == ""


async def test_model_failure_before_validation_is_reported(prepare, groq):
    groq.replies = [401]
    with pytest.raises(ModelUnavailable, match="HTTP 401"):
        await prepare()
    assert len(groq.requests) == 1


async def test_rules_still_run_if_the_model_never_validates(prepare, groq, opera):
    opera.results["validate_expense_claim"] = NOT_READY
    groq.replies = [says("done")]
    assert await prepare() == ""
    assert len(groq.requests) == 8
    assert opera.called[-1] == ("validate_expense_claim", {"run_id": "run-1"})
    assert prepare.events[-1]["key"] == "validate"


async def test_parallel_calls_run_in_order_and_stop_when_ready(prepare, groq, opera):
    opera.results["search_branches"] = {"ok": True, "branches": []}
    groq.replies = [calls(("search_branches", {"query": "x"}), VALIDATE, ("search_branches", {"query": "y"}))]
    assert await prepare() == READY_SUMMARY
    assert [name for name, _ in opera.called] == ["get_expense_context", "search_branches", "validate_expense_claim"]


async def test_vendor_results_are_trimmed_for_the_model(prepare, groq, opera):
    vendor = {"vendor_id": 1, "name": "A", "gstin": "G", "bank": "secret"}
    opera.results["search_vendors"] = {"ok": True, "vendors": [vendor] * 9}
    groq.replies = [calls(("search_vendors", {"branch_id": 5})), calls(VALIDATE)]
    await prepare()
    seen = json.loads(groq.requests[1]["messages"][-1]["content"])
    assert seen["vendors"] == [{"vendor_id": 1, "name": "A", "gstin": "G"}] * 5


@pytest.mark.parametrize("bad", ["not json", "{"])
async def test_malformed_arguments_do_not_lose_the_call(prepare, groq, opera, bad):
    groq.replies = [calls(("validate_expense_claim", bad))]
    assert await prepare() == READY_SUMMARY
    assert opera.called[-1][1] == {"run_id": "run-1"}


async def test_unknown_tool_is_refused_and_the_run_continues(prepare, groq, opera):
    groq.replies = [calls(("create_expense_claim", {})), calls(VALIDATE)]
    assert await prepare() == READY_SUMMARY
    assert "create_expense_claim" not in [name for name, _ in opera.called]


async def test_tools_going_down_stops_the_run(prepare, groq, opera):
    opera.results["validate_expense_claim"] = ConnectionError("gone")
    groq.replies = [calls(VALIDATE)]
    with pytest.raises(ToolsUnavailable, match=r"MCP server is unreachable \(ConnectionError\)"):
        await prepare()

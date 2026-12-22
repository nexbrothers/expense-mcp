import json

import pytest

from expense_agent.chat_agent import answer, clean_text

from .conftest import calls, says

CLAIM = {"expense_claim_number": "EXP-1", "status": "Pending", "amount": 300}
LISTED = {"ok": True, "matching": 1, "matching_amount": 300, "claims": [CLAIM]}
LIST = ("list_my_expenses", {"status": "Pending"})


@pytest.fixture(autouse=True)
def _fakes(groq, opera, sleeps):
    opera.results = {"list_my_expenses": LISTED}


async def test_cards_come_from_tool_data(groq, opera):
    groq.replies = [calls(LIST), says("You have **one** claim.")]
    reply = await answer("conv-1", "my claims", [])
    assert reply["text"] == "You have one claim."
    assert reply["blocks"] == [{"type": "table", "matching": 1, "total": 300, "rows": [CLAIM]}]
    assert reply["memory"] == "You have one claim. [claims shown: EXP-1]"
    assert opera.called == [("list_my_expenses", {"status": "Pending", "conversation_id": "conv-1"})]
    assert [s["kind"] for s in reply["trace"]["steps"]] == ["model", "tool", "model"]


async def test_history_order_and_tools_offered(groq):
    groq.replies = [says("Hi")]
    await answer("c", "now", [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}])
    sent = groq.requests[0]
    assert [(m["role"], m["content"]) for m in sent["messages"][1:]] == [
        ("user", "a"), ("assistant", "b"), ("user", "now")]
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in sent["tools"]}
    assert set(tools) == {"get_my_profile", "list_my_expenses", "get_expense_details", "spending_summary",
                          "get_budget_status", "show_bill_upload"}
    assert all("conversation_id" not in p["properties"] for p in tools.values())


async def test_model_cannot_read_another_conversation(groq, opera):
    groq.replies = [calls(("list_my_expenses", {"conversation_id": "someone-else"})), says("ok")]
    await answer("mine", "x", [])
    assert opera.called[0][1] == {"conversation_id": "mine"}


async def test_count_only_answer_has_no_table_and_exact_counts(groq, opera):
    counts = {"Pending": 16, "Paid": 25}
    opera.results["list_my_expenses"] = {"ok": True, "matching": 41, "matching_amount": 9, "claims": [],
                                         "status_counts": counts, "all_statuses_count": 41}
    groq.replies = [calls(("list_my_expenses", {"limit": 0})), says("41 claims.")]
    assert (await answer("c", "how many", []))["blocks"] == []
    seen = json.loads(groq.requests[1]["messages"][-1]["content"])
    assert seen["status_counts"] == counts and seen["all_statuses_count"] == 41


async def test_each_rejected_claim_keeps_its_own_reason(groq, opera):
    rows = [{**CLAIM, "rejection_reason": "Wrong period"}, {**CLAIM, "rejection_reason": "Attach email"}, CLAIM]
    opera.results["list_my_expenses"] = {**LISTED, "claims": rows}
    groq.replies = [calls(LIST), says("ok")]
    await answer("c", "why", [])
    seen = json.loads(groq.requests[1]["messages"][-1]["content"])["claims"]
    assert [c.get("rejection_reason") for c in seen] == ["Wrong period", "Attach email", None]


async def test_upload_box_is_shown_once(groq):
    groq.replies = [calls(("show_bill_upload", {}), ("show_bill_upload", {})), says("Attach the bill.")]
    assert (await answer("c", "new claim", []))["blocks"] == [{"type": "upload"}]


async def test_failed_tool_is_told_to_the_model(groq, opera):
    opera.results["list_my_expenses"] = ConnectionError("gone")
    groq.replies = [calls(LIST), says("I could not load them.")]
    reply = await answer("c", "x", [])
    assert reply["text"] == "I could not load them." and reply["blocks"] == []
    assert "unreachable" in json.loads(groq.requests[1]["messages"][-1]["content"])["error"]


async def test_endless_tool_calls_end_with_a_plain_answer(groq):
    groq.replies = [calls(LIST)]
    reply = await answer("c", "x", [])
    assert len(groq.requests) == 5
    assert reply["text"] == "Here is what I found."


async def test_tools_are_withheld_after_eight_results(groq):
    groq.replies = [calls(*[LIST] * 8), says("Done")]
    await answer("c", "x", [])
    assert not groq.requests[1].get("tools")


async def test_model_outage_is_explained(groq):
    groq.replies = [500]
    reply = await answer("c", "x", [])
    assert reply["text"] == "The AI service is busy or unavailable (HTTP 500). Please try again in a minute."


def test_repeated_answer_is_shown_once():
    assert clean_text("You have one pending claim." * 2) == "You have one pending claim."

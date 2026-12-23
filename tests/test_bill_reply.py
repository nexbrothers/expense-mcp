import pytest

from expense_agent.bill_reply import write_reply
from expense_agent.tracing import Trace

from .conftest import says

FACTS = {"stage": "needs_attention", "bill": {"amount": "₹4,000", "bill_number": "324", "bill_date": "30 Nov 2026"},
         "problems": ["This bill is already claimed in EXP-MP14-01-2612-028."]}


@pytest.mark.parametrize("written, shown", [
    ("Your ₹4,000 bill is already in EXP-MP14-01-2612-028.", "Your ₹4,000 bill is already in EXP-MP14-01-2612-028."),
    ("It is in **EXP\u2011MP14\u201101\u20112612\u2011028**.", "It is in EXP-MP14-01-2612-028."),
    ("Your ₹4,000.00 bill is already in EXP-MP14-01-2612-028.", "Your ₹4,000.00 bill is already in EXP-MP14-01-2612-028."),
    ("Your ₹5,000 bill is already in EXP-MP14-01-2612-028.", ""),  # a number it was not given
    ("Your ₹4,000 bill cannot be sent.", ""),  # does not say which claim
    ("", ""),
])
async def test_only_faithful_replies_are_shown(groq, written, shown):
    groq.replies = [says(written)]
    assert await write_reply(FACTS, Trace()) == shown


async def test_no_reply_when_the_model_is_out_of_quota(groq, sleeps):
    groq.replies, groq.retry_after = [429], "864"
    assert await write_reply(FACTS, Trace()) == ""

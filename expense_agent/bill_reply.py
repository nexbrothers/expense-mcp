"""What the assistant says about one bill. The model writes the words; Opera's rules supply every fact."""
import asyncio
import json
import re
from typing import Any, Dict

from langchain_core.messages import HumanMessage, SystemMessage

from .errors import ModelUnavailable
from .models import call_model, fallback_model, tool_model
from .prompts import BILL_REPLY_PROMPT
from .tracing import Trace

MAX_TOKENS = 700  # includes the model's own reasoning
MAX_SECONDS = 15  # the reply is a nicety: never keep someone waiting for it
WARMTH = 0.5  # a little variety, so replies do not all sound the same

_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CLAIM = re.compile(r"\bEXP-[\w-]*\w")


def _numbers(text: str) -> set:
    return {float(n.replace(",", "")) for n in _NUMBER.findall(text)}


def is_faithful(text: str, facts: Dict[str, Any]) -> bool:
    """No number that is not in the facts, and every claim named in a problem is named in the reply."""
    source = json.dumps(facts, ensure_ascii=False, default=str)
    blocking = set(_CLAIM.findall(" ".join(facts.get("problems") or [])))
    return bool(text) and _numbers(text) <= _numbers(source) and blocking <= set(_CLAIM.findall(text))


async def write_reply(facts: Dict[str, Any], trace: Trace) -> str:
    """The reply, or "" when the model is unavailable, slow or not faithful to the facts."""
    messages = [SystemMessage(BILL_REPLY_PROMPT), HumanMessage(json.dumps(facts, ensure_ascii=False, default=str))]
    try:
        model, backup = (m.model_copy(update={"temperature": WARMTH})
                         for m in (tool_model(MAX_TOKENS), fallback_model(MAX_TOKENS)))
        message = await asyncio.wait_for(
            call_model(lambda m: m.ainvoke(messages), model, trace=trace, purpose="bill_reply", fallback=backup),
            MAX_SECONDS)
    except (ModelUnavailable, asyncio.TimeoutError):
        return ""
    # Models like typographic hyphens, which would break claim numbers.
    text = re.sub("[\u2010\u2011]", "-", message.text).replace("\u202f", " ").replace("**", "").strip()
    return text if is_faithful(text, facts) else ""

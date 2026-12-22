"""Groq chat models and the one retry policy every model call goes through."""
import asyncio
import math
import time
from typing import Any, Awaitable, Callable, Optional

import groq
import httpx
from langchain_core.messages import AIMessage
from langchain_groq import ChatGroq

from .config import settings
from .errors import ModelUnavailable
from .tracing import Trace

MAX_ATTEMPTS = 5
RETRY_STATUSES = (400, 429, 500, 502, 503)  # 400 includes malformed tool calls, which a retry fixes
MAX_WAIT_SECONDS = 45.0


def _model(name: str, max_tokens: int, reasoning_effort: str) -> ChatGroq:
    if not settings.groq_api_key.get_secret_value():
        raise ModelUnavailable("GROQ_API_KEY is not configured.")
    # Retries are off here: call_model decides when to wait and when to switch model.
    return ChatGroq(model=name, api_key=settings.groq_api_key, temperature=0, max_tokens=max_tokens,
                    reasoning_effort=reasoning_effort, max_retries=0, timeout=90)


def vision_model() -> ChatGroq:
    return _model(settings.vision_model, 1500, "none")


def tool_model(max_tokens: int) -> ChatGroq:
    return _model(settings.tool_model, max_tokens, "low")


def fallback_model(max_tokens: int) -> ChatGroq:
    return _model(settings.fallback_tool_model, max_tokens, "low")


def _wait_seconds(response: httpx.Response, attempt: int) -> float:
    try:
        return float(response.headers.get("retry-after"))
    except (TypeError, ValueError):
        return 3.0 * (attempt + 1)


async def call_model(
    ask: Callable[[ChatGroq], Awaitable[AIMessage]], model: ChatGroq, *,
    trace: Trace, purpose: str, fallback: Optional[ChatGroq] = None,
) -> AIMessage:
    """Ask the model, retrying short outages. A rate limit switches to `fallback` at once when there
    is one, otherwise it is waited out, unless the wait is too long to keep someone waiting (a daily
    limit). Every attempt is added to `trace`."""
    last = "no response"
    for attempt in range(MAX_ATTEMPTS):
        delay = 2.0 * (attempt + 1)
        started = time.monotonic()
        step = {"kind": "model", "purpose": purpose, "model": model.model_name}

        def record(status: Any, **details: Any) -> None:
            trace.append({**step, "status": status, "ms": round((time.monotonic() - started) * 1000), **details})

        trace.start(**step)
        try:
            message = await ask(model)
        except groq.APIStatusError as exc:
            record(exc.status_code)
            last = f"HTTP {exc.status_code}"
            if exc.status_code not in RETRY_STATUSES:
                break
            if exc.status_code == 429:
                if fallback is not None and model is not fallback:
                    model = fallback
                    continue
                delay = _wait_seconds(exc.response, attempt)
                if delay > MAX_WAIT_SECONDS:
                    minutes = math.ceil(delay / 60)
                    raise ModelUnavailable("The AI has reached its usage limit. Please try again in about "
                                           f"{minutes} minute{'' if minutes == 1 else 's'}.") from exc
        except groq.APIConnectionError as exc:  # includes timeouts
            last = type(exc).__name__
            record(last)
        else:
            usage = message.usage_metadata or {}
            record(200, prompt_tokens=usage.get("input_tokens"), completion_tokens=usage.get("output_tokens"),
                   calls=[c["name"] for c in (*message.tool_calls, *message.invalid_tool_calls)])
            return message
        if attempt < MAX_ATTEMPTS - 1:
            await asyncio.sleep(delay)
    raise ModelUnavailable(f"The AI service is busy or unavailable ({last}). Please try again in a minute.")

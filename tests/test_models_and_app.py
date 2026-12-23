import io
import json

import httpx
import pytest
from PIL import Image

from expense_agent import app as service
from expense_agent import claim_agent, models, tools
from expense_agent.config import settings
from expense_agent.errors import ModelUnavailable, ToolsUnavailable
from expense_agent.tracing import Trace

from .conftest import calls, says

AUTH = {"Authorization": "Bearer test-secret-0123456789"}
BILL = json.dumps({"is_bill": True, "fields": {"amount": {"value": "1,200", "confidence": 0.9, "evidence": "1200"}}})


async def ask(fallback=None):
    trace = Trace()
    try:
        message = await models.call_model(lambda m: m.ainvoke("hi"), models.tool_model(50),
                                          trace=trace, purpose="t", fallback=fallback)
        return message.text, trace
    except ModelUnavailable as exc:
        return exc, trace


async def test_rate_limit_switches_model_without_waiting(groq, sleeps):
    groq.replies = [429, says("ok")]
    text, trace = await ask(models.fallback_model(50))
    assert text == "ok" and sleeps == []
    assert [(s["model"], s["status"]) for s in trace] == [("openai/gpt-oss-120b", 429), ("openai/gpt-oss-20b", 200)]
    assert (trace[1]["prompt_tokens"], trace[1]["completion_tokens"]) == (11, 3)


async def test_rate_limit_without_fallback_waits_as_told(groq, sleeps):
    groq.replies = [429, says("ok")]
    assert (await ask())[0] == "ok" and sleeps == [7.0]


async def test_long_rate_limit_is_reported_at_once(groq, sleeps):
    groq.replies, groq.retry_after = [429], "864"
    error, trace = await ask(models.fallback_model(50))
    assert "usage limit" in str(error) and "about 15 minutes" in str(error)
    assert len(trace) == 2 and sleeps == []


async def test_gives_up_after_five_attempts(groq, sleeps):
    groq.replies = [503]
    error, trace = await ask()
    assert "HTTP 503" in str(error) and len(trace) == 5 and sleeps == [2, 4, 6, 8]


async def test_missing_key_is_explained(monkeypatch):
    monkeypatch.setattr(settings, "groq_api_key", type(settings.groq_api_key)(""))
    with pytest.raises(ModelUnavailable, match="GROQ_API_KEY"):
        models.vision_model()


async def test_unreachable_mcp_server(monkeypatch):
    monkeypatch.setattr(settings, "mcp_url", "http://127.0.0.1:9/mcp")
    with pytest.raises(ToolsUnavailable, match="MCP server is unreachable"):
        await tools.load_tools()


@pytest.fixture
def client():
    transport = httpx.ASGITransport(app=service.create_app())
    return httpx.AsyncClient(transport=transport, base_url="http://test", headers=AUTH)


def image():
    data = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(data, "PNG")
    return data.getvalue()


@pytest.mark.parametrize("path", ["/agent/extract", "/agent/claim", "/agent/reply", "/agent/chat", "/mcp"])
async def test_secret_is_required(client, path):
    assert (await client.post(path, headers={"Authorization": "Bearer wrong"})).status_code == 401
    assert (await client.get("/health", headers={"Authorization": ""})).status_code == 200


async def test_extract(client, groq, sleeps):
    groq.replies = [says(BILL)]
    reply = await client.post("/agent/extract", content=image(), headers={"Content-Type": "image/png"})
    assert reply.status_code == 200 and reply.json()["extraction"]["amount"] == 1200
    sent = groq.requests[0]
    assert sent["response_format"] == {"type": "json_object"} and sent["reasoning_effort"] == "none"
    assert sent["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("data, reply, status, text", [
    (b"broken", BILL, 422, "The file could not be opened"),
    (None, '{"is_bill": false, "unreadable_reason": "A photo of a cat"}', 422, "A photo of a cat"),
    (None, "no json at all", 503, "could not return a readable result"),
])
async def test_extract_failures(client, groq, data, reply, status, text):
    groq.replies = [says(reply)]
    got = await client.post("/agent/extract", content=data or image(), headers={"Content-Type": "image/png"})
    assert got.status_code == status and text in got.json()["error"]


@pytest.mark.parametrize("failure, line", [
    (None, {"result": {"summary": "fine", "trace": [], "prompts": "da2b5129f8"}}),
    (ToolsUnavailable("down"), {"error": "down"}),
    (KeyError("secret detail"), {"error": None}),
])
async def test_claim_stream(client, monkeypatch, failure, line):
    async def prepare(run_id, extraction, trace, emit):
        await emit({"key": "context"})
        if failure:
            raise failure
        return "fine"
    monkeypatch.setattr(claim_agent, "prepare_claim", prepare)
    reply = await client.post("/agent/claim", json={"run_id": "r", "extraction": {}})
    assert [json.loads(x) for x in reply.text.splitlines()] == [{"event": {"key": "context"}}, line]


async def test_chat_streams_each_step_before_the_answer(client, groq, opera):
    opera.results = {"list_my_expenses": {"ok": True, "matching": 0, "matching_amount": 0, "claims": []}}
    groq.replies = [calls(("list_my_expenses", {"limit": 0})), says("None.")]
    reply = await client.post("/agent/chat", json={"conversation_id": "c", "message": "how many"})
    lines = [json.loads(x) for x in reply.text.splitlines()]
    assert [(key, step["kind"]) for line in lines[:-1] for key, step in line.items()] == [
        ("started", "model"), ("step", "model"), ("started", "tool"), ("step", "tool"),
        ("started", "model"), ("step", "model")]
    assert lines[1]["step"]["calls"] == ["list_my_expenses"]
    assert lines[-1]["result"]["text"] == "None."


async def test_invalid_request(client):
    assert (await client.post("/agent/chat", json={"message": "x"})).status_code == 400

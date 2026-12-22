"""Fakes for the two outside systems: Groq (at the HTTP level, so the real LangChain and Groq client
code runs) and the MCP tools (real schemas, scripted results)."""
import json
import os

os.environ["EXPENSE_AGENT_SERVICE_SECRET"] = "test-secret-0123456789"
os.environ["GROQ_API_KEY"] = "test-key"

import httpx
import pytest
from langchain_core.tools import StructuredTool

from expense_agent import chat_agent, claim_agent, models
from expense_agent.mcp_server import mcp


def says(text):
    return {"content": text}


def calls(*requests):
    """An assistant message asking for tools: calls(("search_branches", {"query": "x"}), ...)"""
    return {"content": None, "tool_calls": [
        {"id": f"c{i}-{name}", "type": "function",
         "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
        for i, (name, args) in enumerate(requests)]}


class FakeGroq:
    """Replies in order. An int is an HTTP error status; the last reply repeats."""

    def __init__(self):
        self.replies, self.requests, self.retry_after = [], [], "7"

    def handler(self, request):
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, int):
            return httpx.Response(reply, headers={"retry-after": self.retry_after}, json={"error": {"message": "x"}})
        return httpx.Response(200, json={
            "id": "1", "object": "chat.completion", "created": 1, "model": self.requests[-1]["model"],
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", **reply}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14}})


@pytest.fixture
def groq(monkeypatch):
    fake, real = FakeGroq(), models.ChatGroq
    monkeypatch.setattr(models, "ChatGroq", lambda **kw: real(
        **kw, http_async_client=httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))))
    return fake


@pytest.fixture
def sleeps(monkeypatch):
    waited = []

    async def sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(models.asyncio, "sleep", sleep)
    return waited


@pytest.fixture
async def opera(monkeypatch):
    """MCP tools with the server's real names and schemas. Set opera.results[name] to a result or an exception."""
    class Opera:
        results, called = {}, []

    fake = Opera()
    fake.results, fake.called = {}, []

    def tool(spec):
        async def run(**arguments):
            fake.called.append((spec.name, arguments))
            result = fake.results[spec.name]
            result = result.pop(0) if isinstance(result, list) else result
            if isinstance(result, Exception):
                raise result
            return json.dumps(result), {"structured_content": result}
        return StructuredTool(name=spec.name, description=spec.description, args_schema=spec.inputSchema,
                              coroutine=run, response_format="content_and_artifact")

    tools = {spec.name: tool(spec) for spec in await mcp.list_tools()}

    async def load():
        return tools

    monkeypatch.setattr(claim_agent, "load_tools", load)
    monkeypatch.setattr(chat_agent, "load_tools", load)
    return fake

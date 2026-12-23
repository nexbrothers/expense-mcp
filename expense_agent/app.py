"""The HTTP service: MCP tools on /mcp and the agents on /agent/*, all behind the service secret.

POST /agent/extract  bill bytes (Content-Type says which kind) -> {"extraction", "trace"}
POST /agent/claim    {"run_id", "extraction"} -> lines of {"event"}, then {"result": {"summary", "trace"}}
POST /agent/reply    {"facts"} -> {"text", "trace"}; text is "" when no usable reply could be written
POST /agent/chat     {"conversation_id", "message", "history"} -> lines of {"started"} and {"step"}, then
                     {"result": {"text", "blocks", "memory", "trace"}}
GET  /health         no secret needed

Known failures give {"error": text safe for the user}, as the last line of a stream or with status
422 (bad file) or 503 (AI unavailable).
"""
import asyncio
import hmac
import json
import logging
from typing import Any, Awaitable, Callable, Dict, List, Literal

from pydantic import BaseModel, ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from . import bill_reply, chat_agent, claim_agent
from .config import settings
from .errors import ModelUnavailable, ToolsUnavailable, UnreadableBill
from .extraction import read_bill
from .mcp_server import mcp
from .prompts import CLAIM_PROMPT_VERSION
from .tracing import Trace

log = logging.getLogger(__name__)
Emit = Callable[[Dict[str, Any]], None]
UNEXPECTED = "Something went wrong while processing the request."


class ClaimRequest(BaseModel):
    run_id: str
    extraction: Dict[str, Any]


class ReplyRequest(BaseModel):
    facts: Dict[str, Any]


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    conversation_id: str
    message: str
    history: List[HistoryMessage] = []


def _error(exc: Exception) -> JSONResponse:
    if isinstance(exc, UnreadableBill):
        return JSONResponse({"error": str(exc)}, 422)
    if isinstance(exc, (ModelUnavailable, ToolsUnavailable)):
        return JSONResponse({"error": str(exc)}, 503)
    log.error("Agent request failed", exc_info=exc)
    return JSONResponse({"error": UNEXPECTED}, 500)


async def extract(request: Request) -> JSONResponse:
    trace = Trace()
    try:
        extraction = await read_bill(await request.body(), request.headers.get("content-type", ""), trace)
    except Exception as exc:
        return _error(exc)
    return JSONResponse({"extraction": extraction, "trace": trace})


def _stream(work: Callable[[Emit], Awaitable[Dict[str, Any]]]) -> StreamingResponse:
    """Run `work` and send what it emits, one JSON object per line, ending in {"result"} or {"error"}."""
    lines: asyncio.Queue = asyncio.Queue()

    async def run() -> None:
        try:
            lines.put_nowait({"result": await work(lines.put_nowait)})
        except (ModelUnavailable, ToolsUnavailable) as exc:
            lines.put_nowait({"error": str(exc)})
        except Exception:
            log.exception("Agent request failed")
            lines.put_nowait({"error": None})
        lines.put_nowait(None)

    async def body():
        task = asyncio.create_task(run())
        try:
            while (line := await lines.get()) is not None:
                yield json.dumps(line, default=str) + "\n"
        finally:
            task.cancel()  # no effect when finished; stops the work if the caller went away

    return StreamingResponse(body(), media_type="application/x-ndjson")


async def claim(request: Request):
    try:
        body = ClaimRequest.model_validate_json(await request.body())
    except ValidationError:
        return JSONResponse({"error": "Invalid request."}, 400)

    async def work(send: Emit) -> Dict[str, Any]:
        async def emit(event: Dict[str, Any]) -> None:
            send({"event": event})

        trace = Trace()
        summary = await claim_agent.prepare_claim(body.run_id, body.extraction, trace, emit)
        return {"summary": summary, "trace": trace, "prompts": CLAIM_PROMPT_VERSION}

    return _stream(work)


async def reply(request: Request) -> JSONResponse:
    try:
        body = ReplyRequest.model_validate_json(await request.body())
    except ValidationError:
        return JSONResponse({"error": "Invalid request."}, 400)
    trace = Trace()
    try:
        text = await bill_reply.write_reply(body.facts, trace)
    except Exception as exc:
        return _error(exc)
    return JSONResponse({"text": text, "trace": trace})


# Entry point for POST /agent/chat: the backend sends a question here.
# It only checks the request and starts the chat agent; the thinking is in chat_agent.answer.
async def chat(request: Request):
    try:
        # read what the backend sent and check it has conversation_id, message and history
        body = ChatRequest.model_validate_json(await request.body())
    except ValidationError:
        # something is missing or wrong: reply "bad request" (400) and stop here
        return JSONResponse({"error": "Invalid request."}, 400)
    # turn each old message into a plain dictionary: {"role": ..., "content": ...}
    history = [m.model_dump() for m in body.history]
    # start the agent and send its updates back one line at a time:
    #   _stream            sends the lines to the backend
    #   lambda send        "send" is how the agent posts an update
    #   chat_agent.answer  does the real work (calls the LLM and tools)
    #   Trace(send)        records each step and sends it as it happens
    return _stream(lambda send: chat_agent.answer(body.conversation_id, body.message, history, Trace(send)))


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


class ServiceAuth:
    """Reject callers that do not hold the shared service secret."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] != "/health":
            supplied = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(supplied, f"Bearer {settings.service_secret}".encode()):
                await JSONResponse({"error": "Unauthorized"}, 401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app():
    """Build the service; refuses to start without a real secret."""
    if len(settings.service_secret) < 16:
        raise RuntimeError("Set EXPENSE_AGENT_SERVICE_SECRET to at least 16 characters.")
    app = mcp.streamable_http_app()
    app.router.routes += [
        Route("/agent/extract", extract, methods=["POST"]),
        Route("/agent/claim", claim, methods=["POST"]),
        Route("/agent/reply", reply, methods=["POST"]),
        Route("/agent/chat", chat, methods=["POST"]),
        Route("/health", health),
    ]
    app.add_middleware(ServiceAuth)
    return app

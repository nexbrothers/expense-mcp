"""Chat agent: answers questions about the user's expenses with read-only tools.

The model writes only the short text; every number on a card comes straight from Opera's data.
It cannot create a claim: it can only offer the bill upload, which leads to review and confirm.
"""
import json
import time
from datetime import date
from typing import Any, Dict, List, Optional

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool

from .cards import blocks_for, for_model
from .errors import ModelUnavailable, ToolsUnavailable
from .middleware import ModelPolicy
from .models import fallback_model, tool_model
from .prompts import CHAT_PROMPT, CHAT_PROMPT_VERSION
from .tools import call_tool, expose, load_tools, select
from .tracing import Trace

MCP_TOOLS = ("get_my_profile", "list_my_expenses", "get_expense_details", "spending_summary", "get_budget_status")
UPLOAD = "show_bill_upload"
MAX_MODEL_CALLS = 5
MAX_TOOL_RESULTS = 8
MAX_TOKENS = 700


class ChatTurn:
    """One question's tool calls: adds the conversation id and collects cards and trace."""

    def __init__(self, conversation_id: str, tools: Dict[str, BaseTool], trace: Trace):
        self.conversation_id, self.tools, self.trace = conversation_id, tools, trace
        self.blocks: List[Dict[str, Any]] = []

    async def call(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        started = time.monotonic()
        self.trace.start(kind="tool", tool=name, args=arguments)
        try:
            result = await call_tool(self.tools[name], {**arguments, "conversation_id": self.conversation_id})
        except ToolsUnavailable as exc:
            result = {"ok": False, "error": str(exc)}
        ok = bool(result.get("ok"))
        compact = for_model(name, result)
        self.trace.append({"kind": "tool", "tool": name, "args": arguments, "ok": ok,
                           "error": None if ok else str(result.get("error"))[:200],
                           "ms": round((time.monotonic() - started) * 1000), "result": compact})
        self.blocks += blocks_for(name, result)
        return compact

    async def show_upload(self) -> str:
        self.trace.append({"kind": "tool", "tool": UPLOAD, "args": {}, "ok": True, "error": None,
                           "ms": 0, "result": None})
        if not any(block["type"] == "upload" for block in self.blocks):
            self.blocks.append({"type": "upload"})
        return json.dumps({"shown": True})

    def agent_tools(self) -> List[BaseTool]:
        upload = StructuredTool(
            name=UPLOAD, coroutine=self.show_upload, args_schema={"type": "object", "properties": {}},
            description="Show the bill upload box. Use when the user wants to create or raise an expense claim, "
                        "or attaches a bill. Claims are only created from an uploaded bill after the user confirms.",
        )
        return [expose(t, self.call, ("conversation_id",)) for t in select(self.tools, MCP_TOOLS)] + [upload]


class LimitToolResults(AgentMiddleware):
    """After enough tool results the model must answer with what it has."""

    async def awrap_model_call(self, request, handler):
        if sum(isinstance(m, ToolMessage) for m in request.messages) >= MAX_TOOL_RESULTS:
            request = request.override(tools=[])
        return await handler(request)


def clean_text(text: str) -> str:
    """Plain text: no asterisks, and no answer that the model wrote twice in a row."""
    text = text.replace("*", "").strip()
    half = len(text) // 2
    if half > 20 and text[:half].strip() == text[half:].strip():
        text = text[:half].strip()
    return text


# The worker for one chat question: build the agent, ask it, and package the answer.
async def answer(conversation_id: str, message: str, history: List[Dict[str, str]],
                 trace: Optional[Trace] = None) -> Dict[str, Any]:
    """Answer one message: {"text", "blocks", "memory", "trace"}. `history` is oldest first."""
    # note the start time, to measure how long the answer takes
    started = time.monotonic()
    # the diary of steps; start an empty one if none was given
    trace = Trace() if trace is None else trace
    # load the tools and keep what this one question uses and produces (cards, steps)
    turn = ChatTurn(conversation_id, await load_tools(), trace)
    # turn old messages into the format the LLM library understands (user or AI message)
    past = [(HumanMessage if m["role"] == "user" else AIMessage)(m["content"]) for m in history]
    # the answer starts empty
    text = ""
    try:
        # build the agent
        agent = create_agent(
            # the brain (LLM) and the tools it is allowed to use
            tool_model(MAX_TOKENS), turn.agent_tools(),
            # the rule book (system prompt), with today's date filled in
            system_prompt=CHAT_PROMPT.format(today=date.today().strftime("%A, %d %B %Y")),
            # safety: limit how much tool data the LLM gets
            middleware=[LimitToolResults(),
                        # use a backup model if needed, record each step, and limit the LLM calls
                        ModelPolicy(fallback_model(MAX_TOKENS), trace, "chat_step", MAX_MODEL_CALLS)],
        )
        # run the agent (the LLM is called here) and take its last message
        last = (await agent.ainvoke({"messages": [*past, HumanMessage(message)]}))["messages"][-1]
        # use it only if it is a real answer, not another request to run a tool
        if isinstance(last, AIMessage) and not last.tool_calls:
            text = clean_text(last.text)
    # the AI could not answer (for example usage limit): show the reason
    except ModelUnavailable as exc:
        text = str(exc)
    # still no answer: use a default sentence
    if not text:
        text = "Here is what I found." if turn.blocks else "I couldn't work that out. Could you rephrase it?"

    # Claim numbers shown are remembered so follow-ups like "why was the second rejected?" resolve.
    shown = [row["expense_claim_number"] for b in turn.blocks if b["type"] == "table" for row in b["rows"]]
    # send everything back
    return {
        # the answer in words
        "text": text,
        # things to draw on screen: table, card, upload box
        "blocks": turn.blocks,
        # what to remember for the next question
        "memory": text + (f" [claims shown: {', '.join(shown)}]" if shown else ""),
        # the steps taken and the time used, for "See how"
        "trace": {"steps": trace, "total_ms": round((time.monotonic() - started) * 1000),
                  "prompt_version": CHAT_PROMPT_VERSION},
    }

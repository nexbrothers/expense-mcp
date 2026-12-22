"""Claim agent: from a bill already read to a draft that Opera's rules have checked.

It cannot create a claim. That tool is not given to the model; it runs only when the user confirms.
"""
import asyncio
import json
import time
from typing import Any, Awaitable, Callable, Dict

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import BaseTool

from .errors import ModelUnavailable, ToolsUnavailable
from .middleware import ModelPolicy
from .models import fallback_model, tool_model
from .prompts import CLAIM_PROMPT
from .tools import call_tool, expose, load_tools, select
from .tracing import Trace

CONTEXT, VALIDATE = "get_expense_context", "validate_expense_claim"
MODEL_TOOLS = ("search_branches", "search_vendors", VALIDATE)
# Read from the bill, so the model is never allowed to write them.
FROM_BILL = ("amount", "bill_number", "bill_date", "bill_due_date", "billing_cycle_from", "billing_cycle_to")
TOOL_TITLES = {
    CONTEXT: "Checking your role and expense policy",
    "search_branches": "Matching the branch",
    "search_vendors": "Looking up the vendor",
    VALIDATE: "Running Opera business rules",
}
MAX_MODEL_CALLS = 8
MAX_TOKENS = 1024
READY_SUMMARY = "Everything needed was found on the bill. Review and create the claim."

Emit = Callable[[Dict[str, Any]], Awaitable[None]]


def summarise(tool: str, result: Dict[str, Any]) -> str:
    """One line about a tool result for the user's timeline."""
    if not result.get("ok"):
        return str(result.get("error"))
    if tool == CONTEXT:
        employee = (result.get("employee") or {}).get("name") or "no employee record"
        return f"{len(result.get('expense_types', []))} expense types available; employee: {employee}"
    if tool == "search_branches":
        return ", ".join(b["branch_name"] for b in result.get("branches", [])[:3]) or "No matching branch"
    if tool == "search_vendors":
        return ", ".join(v["name"] for v in result.get("vendors", [])[:3]) or "No approved vendor matched"
    return "All checks passed" if result.get("ready") else f"{len(result.get('issues') or [])} item(s) need attention"


def compact_context(context: Dict[str, Any]) -> Dict[str, Any]:
    """Only what the model needs to decide, to stay within the provider's token limits."""
    types = context.get("expense_types", [])
    branch = context.get("default_branch")
    return {
        "expense_types": [t["expense_type"] for t in types],
        "vendor_required": [t["expense_type"] for t in types if t["vendor_required"]],
        "line_items": {t["expense_type"]: t["line_items"] for t in types if t["line_items"]},
        "default_branch": {k: branch[k] for k in ("id", "branch_name", "branch_code")} if branch else None,
    }


class ClaimRun:
    """One bill's tool calls: adds the run id, reports each step and remembers the outcome."""

    def __init__(self, run_id: str, tools: Dict[str, BaseTool], trace: Trace, emit: Emit):
        self.run_id, self.tools, self.trace, self.emit = run_id, tools, trace, emit
        self.validated = self.ready = False
        self._steps = 0
        self._one_at_a_time = asyncio.Lock()  # the draft is shared, so parallel tool calls must queue

    async def call(self, name: str, arguments: Dict[str, Any], key: str = "") -> Dict[str, Any]:
        self._steps += 1
        event = {"key": key or f"tool-{self._steps}", "title": TOOL_TITLES[name], "tool": name}
        await self.emit({**event, "status": "running", "detail": ""})
        started = time.monotonic()
        result = await call_tool(self.tools[name], {**arguments, "run_id": self.run_id})
        ok = bool(result.get("ok"))
        self.trace.append({"kind": "tool", "tool": name, "args": arguments, "ok": ok,
                           "summary": summarise(name, result),
                           "ms": round((time.monotonic() - started) * 1000)})
        await self.emit({**event, "status": "done" if ok else "failed", "detail": summarise(name, result)})
        if name == VALIDATE and ok:
            self.validated, self.ready = True, bool(result.get("ready"))
        return result

    async def call_for_model(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        async with self._one_at_a_time:
            if self.ready:
                return {"ok": True, "skipped": "The draft is already complete."}
            result = await self.call(name, arguments)
        if name == "search_vendors" and result.get("ok"):
            return {"ok": True, "vendors": [{k: v[k] for k in ("vendor_id", "name", "gstin")}
                                            for v in result["vendors"][:5]]}
        return result


class FinishWhenValidated(AgentMiddleware):
    """Stop as soon as the draft passes every rule; never let the model finish without validating."""

    def __init__(self, run: ClaimRun):
        super().__init__()
        self.run = run

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime):
        return {"jump_to": "end"} if self.run.ready else None

    @hook_config(can_jump_to=["model"])
    async def aafter_model(self, state, runtime):
        if state["messages"][-1].tool_calls or self.run.validated:
            return None
        return {"messages": [HumanMessage("Call validate_expense_claim before finishing.")], "jump_to": "model"}


async def prepare_claim(run_id: str, extraction: Dict[str, Any], trace: Trace, emit: Emit) -> str:
    """Prepare and validate the draft. Returns the closing note for the user (may be empty)."""
    tools = await load_tools()
    run = ClaimRun(run_id, tools, trace, emit)
    visible = [
        expose(tool, run.call_for_model, ("run_id", *FROM_BILL) if tool.name == VALIDATE else ("run_id",))
        for tool in select(tools, MODEL_TOOLS)
    ]
    context = await run.call(CONTEXT, {}, key="context")
    if not context.get("ok"):
        raise ToolsUnavailable(context.get("error"))

    agent = create_agent(
        tool_model(MAX_TOKENS), visible, system_prompt=CLAIM_PROMPT,
        middleware=[FinishWhenValidated(run),
                    ModelPolicy(fallback_model(MAX_TOKENS), trace, "agent_step", MAX_MODEL_CALLS)],
    )
    request = json.dumps({
        "bill": {name: entry["value"] for name, entry in extraction["fields"].items()},
        "line_items": extraction["line_items"][:8],
        "context": compact_context(context),
    }, default=str)
    try:
        state = await agent.ainvoke({"messages": [HumanMessage(request)]})
    except ModelUnavailable:
        if not run.validated:
            raise
        return ""  # The draft is already prepared; only the closing note is lost.

    if run.ready:
        return READY_SUMMARY
    if not run.validated:  # The model never got a validation through; the user still sees the real rules.
        result = await run.call(VALIDATE, {}, key="validate")
        if not result.get("ok"):
            raise ToolsUnavailable(result.get("error"))
        return ""
    last = state["messages"][-1]
    if isinstance(last, AIMessage) and not last.tool_calls:
        return last.text.replace("**", "").strip()
    return ""

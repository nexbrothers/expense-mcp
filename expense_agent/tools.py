"""MCP tools as LangChain tools.

The model only sees the arguments it may decide. Identity (`run_id`, `conversation_id`) is added
here, and bill values it must not change are removed from what it sees.
"""
import copy
import json
import logging
from typing import Any, Awaitable, Callable, Dict, Iterable, List

from langchain_core.tools import BaseTool, StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from .config import settings
from .errors import ToolsUnavailable

log = logging.getLogger(__name__)
Result = Dict[str, Any]


def _root_cause(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup):
        exc = exc.exceptions[0]
    return exc


def _unreachable(exc: Exception) -> ToolsUnavailable:
    cause = _root_cause(exc)
    log.warning("MCP request failed: %r", cause)
    return ToolsUnavailable(f"MCP server is unreachable ({type(cause).__name__}).")


async def load_tools() -> Dict[str, BaseTool]:
    """Every tool the MCP server offers, by name."""
    client = MultiServerMCPClient({"opera": {
        "transport": "streamable_http",
        "url": settings.mcp_url,
        "headers": {"Authorization": f"Bearer {settings.service_secret}"},
    }})
    try:
        return {tool.name: tool for tool in await client.get_tools()}
    except Exception as exc:
        raise _unreachable(exc) from exc


async def call_tool(tool: BaseTool, arguments: Dict[str, Any]) -> Result:
    """Run one MCP tool and return its structured result: {"ok": bool, ...}."""
    try:
        message = await tool.ainvoke({"type": "tool_call", "id": tool.name, "name": tool.name, "args": arguments})
    except Exception as exc:
        raise _unreachable(exc) from exc
    if message.status == "error":
        return {"ok": False, "error": message.text or f"Tool {tool.name} failed."}
    return (message.artifact or {}).get("structured_content") or json.loads(message.text or "{}")


def expose(tool: BaseTool, run: Callable[[str, Dict[str, Any]], Awaitable[Result]],
           hidden: Iterable[str]) -> StructuredTool:
    """The tool as the model sees it: `hidden` arguments removed, calls routed through `run`."""
    hidden = set(hidden)
    schema = copy.deepcopy(tool.args_schema)
    schema["properties"] = {
        name: {k: v for k, v in prop.items() if k != "title"}
        for name, prop in schema.get("properties", {}).items() if name not in hidden
    }
    schema["required"] = [name for name in schema.get("required", []) if name not in hidden]

    async def call(**arguments: Any) -> str:
        allowed = {k: v for k, v in arguments.items() if k in schema["properties"]}
        return json.dumps(await run(tool.name, allowed), default=str)

    return StructuredTool(name=tool.name, description=tool.description or tool.name,
                          args_schema=schema, coroutine=call)


def select(tools: Dict[str, BaseTool], names: Iterable[str]) -> List[BaseTool]:
    missing = [name for name in names if name not in tools]
    if missing:
        raise ToolsUnavailable(f"MCP server does not offer: {', '.join(missing)}.")
    return [tools[name] for name in names]

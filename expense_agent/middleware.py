"""LangChain middleware shared by the agents."""
from langchain.agents.middleware import AgentMiddleware, hook_config
from langchain_core.messages import AIMessage

from .models import call_model
from .tracing import Trace


def _repair_tool_calls(message: AIMessage) -> AIMessage:
    """A tool call whose arguments are not valid JSON is run without arguments, so the tool can say
    what is missing, instead of being silently dropped."""
    if not message.invalid_tool_calls:
        return message
    repaired = [{"type": "tool_call", "id": c["id"], "name": c["name"], "args": {}}
                for c in message.invalid_tool_calls]
    return AIMessage(content=message.content, id=message.id, usage_metadata=message.usage_metadata,
                     tool_calls=[*message.tool_calls, *repaired])


class ModelPolicy(AgentMiddleware):
    """Retry, fallback model, tracing and a cap on model calls. One instance per agent run."""

    def __init__(self, fallback, trace: Trace, purpose: str, max_calls: int):
        super().__init__()
        self.fallback, self.trace, self.purpose, self.max_calls = fallback, trace, purpose, max_calls
        self.calls = 0

    @hook_config(can_jump_to=["end"])
    async def abefore_model(self, state, runtime):
        if self.calls >= self.max_calls:
            return {"jump_to": "end"}
        self.calls += 1
        return None

    async def awrap_model_call(self, request, handler):
        async def ask(model) -> AIMessage:
            return (await handler(request.override(model=model))).result[0]

        message = await call_model(ask, request.model, fallback=self.fallback, trace=self.trace, purpose=self.purpose)
        return _repair_tool_calls(message)

"""Settings, read once from the environment. Secrets never live in the repo."""
from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings


def _env(name: str, default):
    return Field(default, validation_alias=AliasChoices(name))


class Settings(BaseSettings):
    service_secret: str = _env("EXPENSE_AGENT_SERVICE_SECRET", "")
    backend_url: str = _env(
        "OPERA_BACKEND_URL", "http://127.0.0.1:8001/opera-services/v4/opera/expense-agent/internal")
    host: str = _env("MCP_HOST", "127.0.0.1")
    port: int = _env("MCP_PORT", 8775)
    mcp_url: str = _env("EXPENSE_AGENT_MCP_URL", "http://127.0.0.1:8775/mcp")

    groq_api_key: SecretStr = _env("GROQ_API_KEY", SecretStr(""))
    vision_model: str = _env("EXPENSE_AGENT_VISION_MODEL", "qwen/qwen3.8-27b")
    tool_model: str = _env("EXPENSE_AGENT_TOOL_MODEL", "openai/gpt-oss-120b")
    # Used when the main model is rate limited; it has its own quota.
    fallback_tool_model: str = _env("EXPENSE_AGENT_FALLBACK_MODEL", "openai/gpt-oss-20b")


settings = Settings()
settings.backend_url = settings.backend_url.rstrip("/")

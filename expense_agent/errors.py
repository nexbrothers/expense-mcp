"""Failures with a message that is safe to show to the user."""


class ModelUnavailable(RuntimeError):
    """The model provider failed or returned something unusable."""


class UnreadableBill(ValueError):
    """The file is corrupt or is not a readable bill."""


class ToolsUnavailable(RuntimeError):
    """The MCP server could not be reached or refused the request."""

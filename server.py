"""Start the expense agent service (agents and MCP tools). See expense_agent/app.py for the routes."""
import logging

import uvicorn

from expense_agent.app import create_app
from expense_agent.config import settings

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    uvicorn.run(create_app(), host=settings.host, port=settings.port)

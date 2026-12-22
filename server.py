"""MCP server exposing the tools the Opera expense agent needs.

It holds no business logic: every tool forwards to an Opera backend endpoint,
where permissions, budget rules and claim creation already live. Tools are keyed
by `run_id`; the backend resolves the user from it, so a model can never act as
somebody else.
"""
from __future__ import annotations

import hmac
import os
from typing import Any

import httpx
import uvicorn
from mcp.server.fastmcp import FastMCP
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

BACKEND_URL = os.environ.get(
    "OPERA_BACKEND_URL", "http://127.0.0.1:8001/opera-services/v4/opera/expense-agent/internal"
).rstrip("/")
SERVICE_SECRET = os.environ.get("EXPENSE_AGENT_SERVICE_SECRET", "")
HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_PORT", "8775"))

mcp = FastMCP("opera-expense-mcp", stateless_http=True, json_response=True, host=HOST, port=PORT)


async def _backend(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Call one internal backend operation and return its structured result."""
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{BACKEND_URL}/{operation}",
                json=payload,
                headers={"X-Agent-Secret": SERVICE_SECRET},
            )
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"Opera backend is unreachable ({type(exc).__name__})."}
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.is_success:
        return {"ok": True, **body}
    detail = body.get("detail") or body.get("error") or f"HTTP {response.status_code}"
    return {"ok": False, "error": str(detail), "status": response.status_code}


@mcp.tool()
async def get_expense_context(run_id: str) -> dict[str, Any]:
    """Expense types the user's role may raise (with line items and vendor rule), the
    user's employee record, allowed branches and today's date."""
    return await _backend("context", {"run_id": run_id})


@mcp.tool()
async def search_branches(run_id: str, query: str) -> dict[str, Any]:
    """Find branches the user may claim for, by branch name, code or city text."""
    return await _backend("branches", {"run_id": run_id, "query": query})


@mcp.tool()
async def search_vendors(run_id: str, branch_id: int, query: str = "", gstin: str = "") -> dict[str, Any]:
    """Find approved vendors for a branch by the merchant name or GSTIN printed on the bill."""
    return await _backend("vendors", {"run_id": run_id, "branch_id": branch_id, "query": query, "gstin": gstin})


@mcp.tool()
async def validate_expense_claim(
    run_id: str,
    expense_type: str | None = None,
    line_item: str | None = None,
    branch_id: int | None = None,
    vendor_id: int | None = None,
    amount: float | None = None,
    bill_number: str | None = None,
    bill_date: str | None = None,
    bill_due_date: str | None = None,
    billing_cycle_from: str | None = None,
    billing_cycle_to: str | None = None,
) -> dict[str, Any]:
    """Save the draft claim and run Opera's rules on it: permissions, dates, vendor,
    budget and duplicates. Only pass fields you have evidence for; dates are YYYY-MM-DD."""
    fields = {key: value for key, value in locals().items() if key != "run_id" and value not in (None, "")}
    return await _backend("validate", {"run_id": run_id, "fields": fields})


@mcp.tool()
async def create_expense_claim(run_id: str) -> dict[str, Any]:
    """Create the validated draft as an Opera expense claim. Safe to retry: a run creates
    at most one claim."""
    return await _backend("create", {"run_id": run_id})


@mcp.tool()
async def list_my_expenses(
    conversation_id: str, status: str = "", month: int = 0, year: int = 0,
    expense_type: str = "", search: str = "", limit: int = 10, sort: str = "newest",
) -> dict[str, Any]:
    """The user's expense claims, newest first. Filter by status (Pending, Approved, Rejected,
    Paid, Partially Paid), claim month and year (numbers), expense type text, or free text
    (claim number, bill number, branch). sort is newest, amount_high or amount_low; use amount_high for
    "biggest". Returns up to `limit` claims plus the matching count and total."""
    return await _backend("chat/expenses", {
        "conversation_id": conversation_id, "status": status, "month": month, "year": year,
        "expense_type": expense_type, "search": search, "limit": limit, "sort": sort})


@mcp.tool()
async def get_expense_details(conversation_id: str, claim_number: str) -> dict[str, Any]:
    """One claim in full: line items, status, who must approve next, approval history and,
    for a rejected claim, the rejection reason."""
    return await _backend("chat/details", {"conversation_id": conversation_id, "claim_number": claim_number})


@mcp.tool()
async def spending_summary(conversation_id: str, year: int = 0, month: int = 0) -> dict[str, Any]:
    """Total claimed per month for a calendar year (rejected claims excluded) and, when a
    month is given, the split by expense type for that month."""
    return await _backend("chat/spending", {"conversation_id": conversation_id, "year": year, "month": month})


@mcp.tool()
async def get_budget_status(
    conversation_id: str, month: int = 0, year: int = 0, expense_type: str = ""
) -> dict[str, Any]:
    """Allocated, used and remaining budget per expense type for the user's branch and a month
    (defaults to the current month). Optionally narrow by expense type text."""
    return await _backend("chat/budget", {
        "conversation_id": conversation_id, "month": month, "year": year, "expense_type": expense_type})


class ServiceAuth(BaseHTTPMiddleware):
    """Reject callers that do not hold the shared service secret."""

    async def dispatch(self, request, call_next):
        supplied = request.headers.get("authorization", "")
        if not hmac.compare_digest(supplied, f"Bearer {SERVICE_SECRET}"):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await call_next(request)


def create_app():
    """Build the authenticated streamable-HTTP app; refuses to start without a secret."""
    if len(SERVICE_SECRET) < 16:
        raise RuntimeError("Set EXPENSE_AGENT_SERVICE_SECRET to at least 16 characters.")
    app = mcp.streamable_http_app()
    app.add_middleware(ServiceAuth)
    return app


if __name__ == "__main__":
    uvicorn.run(create_app(), host=HOST, port=PORT)

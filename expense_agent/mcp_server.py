"""MCP tools the agents use.

They hold no business logic: every tool forwards to an Opera backend endpoint, where permissions,
budget rules and claim creation live. Tools are keyed by `run_id` or `conversation_id`; the backend
resolves the user from it, so a model can never act as somebody else.
"""
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

from .config import settings

mcp = FastMCP("opera-expense-mcp", stateless_http=True, json_response=True,
              host=settings.host, port=settings.port)


async def _backend(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Call one internal backend operation and return its structured result."""
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{settings.backend_url}/{operation}",
                json=payload,
                headers={"X-Agent-Secret": settings.service_secret},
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
async def get_my_profile(conversation_id: str) -> dict[str, Any]:
    """Who the user is: name, role, assigned branches and the expense types they may claim."""
    return await _backend("chat/profile", {"conversation_id": conversation_id})


@mcp.tool()
async def list_my_expenses(
    conversation_id: str, status: str = "", month: int = 0, year: int = 0,
    expense_type: str = "", search: str = "", limit: int = 10, sort: str = "newest",
) -> dict[str, Any]:
    """Expense claims the signed-in user raised (never other people's), newest first. Filter by status (Pending, Approved, Rejected,
    Paid, Partially Paid), claim month and year (numbers), expense type text, or free text
    (claim number, bill number, branch, rejection reason). sort is newest, amount_high or amount_low; use amount_high for
    "biggest". Returns up to `limit` claims (each rejected one with its rejection_reason), the
    exact matching count and total, status_counts for every status, and all_statuses_count. limit 0
    returns the counts without any claims: only for "how many" questions, never for "which" or "show"."""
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
    """Total the signed-in user claimed per month and for the whole calendar year (`year_total`), rejected claims
    excluded, and, when a month is given, the split by expense type for that month. Not for counting claims."""
    return await _backend("chat/spending", {"conversation_id": conversation_id, "year": year, "month": month})


@mcp.tool()
async def get_budget_status(
    conversation_id: str, month: int = 0, year: int = 0, expense_type: str = ""
) -> dict[str, Any]:
    """Allocated, used and remaining budget per expense type for the user's branch and a month
    (defaults to the current month). Optionally narrow by expense type text."""
    return await _backend("chat/budget", {
        "conversation_id": conversation_id, "month": month, "year": year, "expense_type": expense_type})

"""Turns real tool results into what the user sees (cards) and what the model sees (compact data)."""
from typing import Any, Dict, List


def blocks_for(name: str, result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Cards and tables built from real tool output only."""
    if not result.get("ok"):
        return []
    if name == "list_my_expenses":
        if not result.get("claims"):
            return []
        return [{"type": "table", "matching": result["matching"], "total": result["matching_amount"],
                 "rows": result["claims"]}]
    if name == "get_expense_details":
        return [{"type": "claim", "claim": {k: v for k, v in result.items() if k != "ok"}}]
    if name == "spending_summary":
        return [{"type": "spending", "year": result["year"], "month": result["month"],
                 "months": result["months"], "by_type": result["by_type"]}] if result["months"] else []
    if name == "get_budget_status":
        return [{"type": "budget", **{k: result[k] for k in ("month_name", "year", "budgets")}}] \
            if result.get("budgets") else []
    if name == "show_bill_upload":
        return [{"type": "upload"}]
    return []


def for_model(name: str, result: Dict[str, Any]) -> Dict[str, Any]:
    """Compact tool output, to stay inside the provider's token limits."""
    if not result.get("ok"):
        return {"error": result.get("error")}
    if name == "list_my_expenses":
        keys = ("expense_claim_number", "status", "expense_type", "amount", "month", "year", "next_approval_role")
        totals = ("matching", "matching_amount", "status_counts", "all_statuses_count")
        claims = [{k: c.get(k) for k in keys} for c in result["claims"]]
        for shown, claim in zip(claims, result["claims"]):
            if claim.get("rejection_reason"):
                shown["rejection_reason"] = claim["rejection_reason"]
        return {**{k: result[k] for k in totals if k in result}, "claims": claims}
    if name == "get_expense_details":
        return {k: result.get(k) for k in ("expense_claim_number", "status", "next_approval_role", "month", "year",
                                           "rejection_reason", "line_items", "history")} | {
            "attachment_count": len(result.get("attachments") or [])}
    return {k: v for k, v in result.items() if k != "ok"}

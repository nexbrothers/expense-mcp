"""State fixtures: seed a bill-reading result straight into the local database, then exercise the
real rules through the real /revise endpoint. No model is involved, so results are exact and free."""
import json
import uuid
from typing import Any, Dict, Optional

from . import stack


def seed_run(extraction: Dict[str, Any], role: str = "hub_incharge", status: str = "ready",
             file_sha: Optional[str] = None, injection_flags: Optional[list] = None) -> str:
    """Insert one agent run, as if a bill had just been read. Returns its run_id."""
    run_id = str(uuid.uuid4())
    data = {"is_bill": True, "line_items": [], "injection_flags": injection_flags or [], "unreadable_reason": None,
            **extraction}
    sha = file_sha or uuid.uuid4().hex + uuid.uuid4().hex
    attachment = {"path": f"eval/{run_id}.pdf", "bucket": "local-eval", "file_name": "eval-fixture.pdf",
                  "file_type": "pdf", "content_type": "application/pdf"}
    stack.sql(f"""
        INSERT INTO opera_expense_agent_run (run_id, user_email, role_name, status, file_sha256, attachment,
                                             events, extraction, draft, validation)
        VALUES ({stack.lit(run_id)}, {stack.lit(stack.demo_identity())}, {stack.lit(role)}, {stack.lit(status)},
                {stack.lit(sha)}, '{json.dumps(attachment)}'::jsonb, '[]'::jsonb,
                {stack.lit(json.dumps(data))}::jsonb, '{{}}'::jsonb, NULL)
    """, write=True)
    return run_id


def delete_run(run_id: str) -> None:
    stack.sql(f"DELETE FROM opera_expense_agent_run WHERE run_id = {stack.lit(run_id)} AND claim_id IS NULL",
              write=True)


def revise(session, run_id: str, fields: Dict[str, Any], base: Optional[str] = None) -> Dict[str, Any]:
    response = session.post(f"{stack.agent_api(base)}/revise", json={"run_id": run_id, "fields": fields}, timeout=90)
    try:
        body = response.json()
    except ValueError:
        body = {}
    return {"http": response.status_code, "body": body}

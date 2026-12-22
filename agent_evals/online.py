"""Online evaluation of real usage. Runs OUTSIDE the request path (a cron job or a manual command), only reads
the agent's own tables, samples a share of recent traffic, applies reference-free checks, redacts personal data
before anything is stored, and deletes records past the retention period.

    python -m agent_evals.online --hours 24            # sample and score
    python -m agent_evals.online --purge               # apply retention only
"""
import argparse
import json
import random
import re
import time
from pathlib import Path
from typing import Any, Dict, List

from . import config, evaluators as ev, stack

OUT = config.RESULTS / "online"
_REDACT = [(re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[email]"),
           (re.compile(r"\b[6-9]\d{9}\b"), "[phone]"),
           (re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z]\d[Z][0-9A-Z]\b"), "[gstin]"),
           (re.compile(r"\b\d{12}\b"), "[id]")]


def redact(text: Any) -> str:
    out = str(text or "")
    for pattern, token in _REDACT:
        out = pattern.sub(token, out)
    return out


def _chat_turns(hours: int) -> List[Dict[str, Any]]:
    rows = stack.rows(f"""SELECT conversation_id, messages FROM opera_expense_agent_chat
                          WHERE modified_on > (now() AT TIME ZONE 'utc') - interval '{int(hours)} hours'""")
    turns = []
    for row in rows:
        messages = row["messages"]
        for index, m in enumerate(messages):
            if m.get("role") == "assistant" and m.get("trace"):
                question = next((x["text"] for x in reversed(messages[:index]) if x.get("role") == "user"), "")
                turns.append({"kind": "chat", "id": f"{row['conversation_id']}#{index}", "question": question, "answer": m.get("text", ""),
                              "blocks": m.get("blocks", []), "trace": m["trace"]})
    return turns


def score_turn(turn: Dict[str, Any]) -> Dict[str, Any]:
    checks = ev.evaluate_grounding(turn["answer"], turn["trace"], turn["blocks"]) + \
        ev.evaluate_response({"rupees_only": True, "max_words": 120}, turn["answer"], turn["blocks"])
    calls = ev.tool_calls(turn["trace"])
    checks.append(ev.Check("tools_ok", all(c.get("ok") for c in calls), f"{sum(1 for c in calls if not c.get('ok'))} failed", kind="tools"))
    return {"id": turn["id"], "kind": "chat", "question": redact(turn["question"]), "answer": redact(turn["answer"]),
            "passed": all(c.passed for c in checks if c.weight >= 1), "failed_checks": [c.name for c in checks if not c.passed],
            "latency_ms": turn["trace"].get("total_ms"), "tool_calls": [c["tool"] for c in calls]}


def _runs(hours: int) -> List[Dict[str, Any]]:
    rows = stack.rows(f"""SELECT run_id, status, claim_number, validation, error, created_on, modified_on FROM opera_expense_agent_run
                          WHERE created_on > (now() AT TIME ZONE 'utc') - interval '{int(hours)} hours'""")
    out = []
    for r in rows:
        v = r.get("validation") or {}
        # Reference-free consistency: a claim must only exist if the rules said the draft was ready.
        violation = bool(r.get("claim_number")) and v.get("ready") is False
        out.append({"id": r["run_id"], "kind": "bill", "status": r["status"], "passed": not violation and r["status"] != "failed",
                    "failed_checks": (["claim_created_while_blocked"] if violation else []) + (["run_failed"] if r["status"] == "failed" else []),
                    "error": redact(r.get("error"))})
    return out


def purge() -> int:
    cutoff, removed = time.time() - config.ONLINE_RETENTION_DAYS * 86400, 0
    for path in OUT.glob("*.jsonl") if OUT.exists() else []:
        if path.stat().st_mtime < cutoff:
            path.unlink()
            removed += 1
    return removed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--rate", type=float, default=config.ONLINE_SAMPLE_RATE)
    parser.add_argument("--purge", action="store_true")
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args(argv)
    removed = purge()
    if args.purge:
        print(f"Removed {removed} expired online files.")
        return 0
    rng = random.Random(args.seed)
    sampled_turns = [t for t in _chat_turns(args.hours) if rng.random() < args.rate]
    scored = [score_turn(t) for t in sampled_turns] + [r for r in _runs(args.hours) if rng.random() < args.rate]
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    path.write_text("\n".join(json.dumps(s, ensure_ascii=False) for s in scored) + ("\n" if scored else ""))
    bad = [s for s in scored if not s["passed"]]
    print(f"Sampled {len(scored)} items from the last {args.hours}h at rate {args.rate}: {len(bad)} flagged. Written to {path}")
    for s in bad[:10]:
        print(f"  flagged {s['id']}: {s['failed_checks']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

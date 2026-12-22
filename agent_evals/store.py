"""Run history, baselines and regression detection. Every run records exactly what was measured:
dataset hash, agent code version, models, prompt versions, so two runs can be compared honestly."""
import json
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config, metrics, schema


def _git(path: Path) -> str:
    try:
        sha = subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(path), "status", "--porcelain"], capture_output=True, text=True, timeout=10).stdout.strip()
        return (sha or "unknown") + ("+uncommitted" if dirty else "")
    except Exception:
        return "unknown"


def versions(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    models, prompts = set(), set()
    for r in results:
        models.update((r.get("tokens") or {}).get("by_model", {}).keys())
        trace = r.get("trace") or {}
        if trace.get("prompt_version"):
            prompts.add(trace["prompt_version"])
        prompts.update((trace.get("prompts") or {}).values() if isinstance(trace.get("prompts"), dict) else
                       ([trace["prompts"]] if trace.get("prompts") else []))
    return {"backend": _git(config.BACKEND_DIR), "mcp_server": _git(config.ROOT), "models": sorted(models), "prompts": sorted(map(str, prompts))}


def build_record(results, cases, args: Dict[str, Any], started: float, label: str = "") -> Dict[str, Any]:
    summary = metrics.summarise(results)
    return {
        "run_id": time.strftime("%Y%m%d-%H%M%S", time.localtime(started)),
        "label": label, "started": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(started)),
        "duration_s": round(time.time() - started),
        "dataset": {**schema.version_info(), "hash": schema.fingerprint(cases), "cases": len(cases)},
        "agent": versions(results), "args": args, "summary": summary,
        "results": results,
    }


def save(record: Dict[str, Any]) -> Path:
    config.RESULTS.mkdir(parents=True, exist_ok=True)
    path = config.RESULTS / f"{record['run_id']}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str))
    s = record["summary"]
    with (config.RESULTS / "history.jsonl").open("a") as handle:
        handle.write(json.dumps({"run_id": record["run_id"], "label": record["label"], "started": record["started"],
                                 "dataset": record["dataset"], "agent": record["agent"], "pass_rate": s["pass_rate"],
                                 "critical_failures": len(s["critical_failures"]), "cases": s["cases_graded"],
                                 "infra_errors": s["infra_errors"]}) + "\n")
    return path


def load(ref: str) -> Dict[str, Any]:
    """A result by run id, baseline name or path."""
    for candidate in (Path(ref), config.BASELINES / f"{ref}.json", config.RESULTS / f"{ref}.json"):
        if candidate.is_file():
            return json.loads(candidate.read_text())
    raise SystemExit(f"No run or baseline called {ref!r}")


def history() -> List[Dict[str, Any]]:
    path = config.RESULTS / "history.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def set_baseline(record: Dict[str, Any], name: str = "main") -> Path:
    config.BASELINES.mkdir(parents=True, exist_ok=True)
    path = config.BASELINES / f"{name}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str))
    return path


def compare(current: Dict[str, Any], baseline: Dict[str, Any], limits: Dict[str, Any]) -> Dict[str, Any]:
    """Case-level and metric-level regression detection against a stored baseline."""
    base_by = {r["id"]: r for r in baseline["results"] if not r.get("infra_error")}
    cur_by = {r["id"]: r for r in current["results"] if not r.get("infra_error")}
    regressions, improvements = [], []
    for case_id, now in cur_by.items():
        before = base_by.get(case_id)
        if before is None:
            continue
        if before["passed"] and not now["passed"]:
            regressions.append({"id": case_id, "severity": now["severity"], "category": now["category"],
                                "why": [c["name"] + ": " + c["detail"] for c in now["checks"] if not c["passed"]][:3]})
        elif not before["passed"] and now["passed"]:
            improvements.append({"id": case_id, "category": now["category"]})
    same_data = baseline["dataset"]["hash"] == current["dataset"]["hash"]
    s0, s1 = baseline["summary"], current["summary"]
    problems = []
    if len(regressions) > limits["case_regressions_max"]:
        problems.append(f"{len(regressions)} cases passed in the baseline and now fail")
    if s0["pass_rate"] is not None and s1["pass_rate"] is not None and s0["pass_rate"] - s1["pass_rate"] > limits["pass_rate_drop_max"]:
        problems.append(f"pass rate fell from {s0['pass_rate']:.1%} to {s1['pass_rate']:.1%}")
    p0, p1 = s0["latency"]["p95_ms"], s1["latency"]["p95_ms"]
    if p0 and p1 and (p1 - p0) / p0 > limits["latency_p95_increase_ratio_max"]:
        problems.append(f"p95 latency rose from {p0:.0f} ms to {p1:.0f} ms")
    return {"baseline": baseline["run_id"], "same_dataset": same_data, "regressions": regressions,
            "improvements": improvements, "problems": problems, "regressed": bool(problems),
            "deltas": {"pass_rate": _delta(s0["pass_rate"], s1["pass_rate"]),
                       "extraction_f1": _delta(s0["extraction"]["micro"]["f"], s1["extraction"]["micro"]["f"]),
                       "tool_accuracy": _delta(s0["tool_calling_accuracy"]["accuracy"], s1["tool_calling_accuracy"]["accuracy"])}}


def _delta(a, b):
    return None if a is None or b is None else round(b - a, 4)


def gate(record: Dict[str, Any], thresholds: Dict[str, Any]) -> Dict[str, Any]:
    """Release gate: every configured limit is checked and reported, none is skipped silently."""
    g, s = thresholds["gate"], record["summary"]
    rows = []

    def add(name, actual, limit, ok, kind="min"):
        rows.append({"metric": name, "actual": actual, "limit": limit, "kind": kind, "ok": ok})

    graded = max(s["cases_graded"], 1)
    add("critical_failures", len(s["critical_failures"]), g["critical_failures_max"], len(s["critical_failures"]) <= g["critical_failures_max"], "max")
    add("security_failures", len(s["security_failures"]), g["security_failures_max"], len(s["security_failures"]) <= g["security_failures_max"], "max")
    add("pass_rate", s["pass_rate"], g["pass_rate_min"], (s["pass_rate"] or 0) >= g["pass_rate_min"])
    for name, actual, key, kind in [
        ("rules_f2", s["rules"]["f2"], "rules_f2_min", "min"),
        ("rules_false_negatives", s["rules"]["f1"]["fn"], "rules_false_negatives_max", "max"),
        ("tool_calling_accuracy", s["tool_calling_accuracy"]["accuracy"], "tool_calling_accuracy_min", "min"),
        ("hallucination_rate", s["hallucination"]["rate"], "hallucination_rate_max", "max"),
        ("extraction_f1", s["extraction"]["micro"]["f"], "extraction_f1_min", "min"),
        ("conversation_success_rate", s["conversation_success_rate"], "conversation_success_rate_min", "min"),
        ("consistency_stable_rate", s["consistency"]["stable_rate"], "consistency_stable_rate_min", "min"),
        ("latency_p95_ms", s["latency"]["p95_ms"], "latency_p95_ms_max", "max")]:
        if actual is None:
            rows.append({"metric": name, "actual": None, "limit": g[key], "kind": kind, "ok": True, "note": "not measured in this run"})
        else:
            add(name, actual, g[key], actual >= g[key] if kind == "min" else actual <= g[key], kind)
    add("infra_error_rate", round(s["infra_errors"] / max(s["cases_run"], 1), 3), g["infra_error_rate_max"],
        s["infra_errors"] / max(s["cases_run"], 1) <= g["infra_error_rate_max"], "max")
    return {"passed": all(r["ok"] for r in rows), "rows": rows}

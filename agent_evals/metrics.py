"""Aggregation: pass rates, field-level P/R/F1, rule-detection P/R/F1/F2, latency percentiles, cost."""
import math
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional

from . import config


def percentile(values: List[float], q: float) -> Optional[float]:
    if not values:
        return None
    data = sorted(values)
    k = (len(data) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return round(data[lo] + (data[hi] - data[lo]) * (k - lo), 1)


def prf(tp: int, fp: int, fn: int, beta: float = 1.0) -> Dict[str, Optional[float]]:
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f = None
    if precision is not None and recall is not None and (precision or recall):
        b2 = beta * beta
        f = (1 + b2) * precision * recall / (b2 * precision + recall)
    return {"precision": _r(precision), "recall": _r(recall), "f": _r(f), "tp": tp, "fp": fp, "fn": fn}


def _r(x):
    return None if x is None else round(x, 4)


def _graded(results):
    """Results that actually measured the agent: infrastructure failures (rate limit, outage) are reported separately."""
    return [r for r in results if not r.get("infra_error")]


def group(results: List[Dict[str, Any]], key: str) -> Dict[str, Dict[str, Any]]:
    buckets = defaultdict(list)
    for r in _graded(results):
        buckets[r[key]].append(r)
    return {k: {"cases": len(v), "passed": sum(1 for r in v if r["passed"]), "pass_rate": _r(sum(1 for r in v if r["passed"]) / len(v)),
                "mean_score": _r(sum(r["score"] for r in v) / len(v))} for k, v in sorted(buckets.items())}


def check_stats(results, kind: str) -> Dict[str, Any]:
    """Pass rate over all checks of one evaluator layer (e.g. tools -> tool-calling accuracy)."""
    checks = [c for r in _graded(results) for c in r["checks"] if c.get("kind") == kind]
    if not checks:
        return {"checks": 0, "accuracy": None}
    return {"checks": len(checks), "accuracy": _r(sum(1 for c in checks if c["passed"]) / len(checks))}


def extraction_prf(results) -> Dict[str, Any]:
    """Field-level micro and per-field precision/recall/F1.
    tp = expected field read correctly; fn = expected field missing or wrong; fp = a wrong value stated where one was expected,
    or a value invented where none exists. A wrong value counts as both an fp and an fn."""
    per = defaultdict(lambda: [0, 0, 0])
    for r in _graded(results):
        if r["suite"] != "extraction":
            continue
        for c in r["checks"]:
            if c["kind"] != "extraction" or not (c["name"].startswith("field:") or c["name"].startswith("no_invention:")):
                continue
            name = c["name"].split(":", 1)[1]
            invention = c["name"].startswith("no_invention:")
            if c["passed"]:
                if not invention:
                    per[name][0] += 1
            else:
                missing = "got None" in c["detail"] or "got ''" in c["detail"]
                if not missing:
                    per[name][1] += 1            # said something wrong
                if not invention:
                    per[name][2] += 1
    total = [sum(v[i] for v in per.values()) for i in range(3)]
    return {"micro": prf(*total), "per_field": {k: prf(*v) for k, v in sorted(per.items())}}


def rules_prf(results) -> Dict[str, Any]:
    """Case-level detection of claims that must be blocked. Positive = 'blocked'.
    FN (a bad claim let through) is the costly error, so F2 (recall-weighted) is reported next to F1."""
    tp = fp = fn = tn = 0
    for r in _graded(results):
        if r["suite"] != "rules":
            continue
        should, did = r["facts"].get("should_block"), r["facts"].get("did_block")
        if should is None or did is None:
            continue
        tp += should and did
        fn += should and not did
        fp += (not should) and did
        tn += (not should) and not did
    return {"f1": prf(tp, fp, fn), "f2": prf(tp, fp, fn, beta=2.0)["f"], "tn": tn}


def latency(results) -> Dict[str, Any]:
    values = [r["latency_ms"] for r in _graded(results) if r.get("latency_ms")]
    return {"p50_ms": percentile(values, 0.5), "p95_ms": percentile(values, 0.95), "max_ms": max(values) if values else None}


def tokens_and_cost(results) -> Dict[str, Any]:
    prompt = sum(r.get("tokens", {}).get("prompt", 0) for r in results)
    completion = sum(r.get("tokens", {}).get("completion", 0) for r in results)
    prices, cost = config.pricing(), None
    if prices:
        cost = 0.0
        for r in results:
            for model, t in (r.get("tokens", {}).get("by_model") or {}).items():
                if model in prices:
                    cost += t["prompt"] / 1e6 * prices[model][0] + t["completion"] / 1e6 * prices[model][1]
    passed = sum(1 for r in _graded(results) if r["passed"])
    return {"prompt_tokens": prompt, "completion_tokens": completion, "cost_usd": _r(cost),
            "cost_per_success_usd": _r(cost / passed) if cost is not None and passed else None,
            "cost_note": "" if prices else "no pricing.json configured, cost not computed"}


def hallucination_rate(results) -> Dict[str, Any]:
    chats = [r for r in _graded(results) if any(c["kind"] == "grounding" for c in r["checks"])]
    bad = [r for r in chats if any(c["kind"] == "grounding" and not c["passed"] for c in r["checks"])]
    return {"answers_checked": len(chats), "ungrounded": len(bad), "rate": _r(len(bad) / len(chats)) if chats else None,
            "case_ids": [r["id"] for r in bad]}


def consistency(results) -> Dict[str, Any]:
    """Cases run several times: share of cases whose pass/fail outcome never changed."""
    by_case = defaultdict(list)
    for r in _graded(results):
        by_case[r["id"]].append(r["passed"])
    repeated = {k: v for k, v in by_case.items() if len(v) > 1}
    if not repeated:
        return {"repeated_cases": 0, "stable_rate": None}
    stable = [k for k, v in repeated.items() if len(set(v)) == 1]
    return {"repeated_cases": len(repeated), "stable_rate": _r(len(stable) / len(repeated)),
            "flaky": sorted(set(repeated) - set(stable))}


def summarise(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    graded = _graded(results)
    passed = sum(1 for r in graded if r["passed"])
    critical = [r for r in graded if r["severity"] == "critical" and not r["passed"]]
    chat = [r for r in graded if r["suite"] in ("chat", "security", "fault")]
    e2e = [r for r in graded if r["suite"] in ("chat", "fault", "extraction")]
    security = [r for r in graded if r["suite"] == "security"]
    return {
        "cases_run": len(results), "cases_graded": len(graded), "infra_errors": len(results) - len(graded),
        "passed": passed, "pass_rate": _r(passed / len(graded)) if graded else None,
        "mean_score": _r(sum(r["score"] for r in graded) / len(graded)) if graded else None,
        "critical_failures": [r["id"] for r in critical],
        "security_failures": [r["id"] for r in security if not r["passed"]],
        "task_completion_rate": _r(sum(1 for r in e2e if r["passed"]) / len(e2e)) if e2e else None,
        "conversation_success_rate": _r(sum(1 for r in chat if r["passed"]) / len(chat)) if chat else None,
        "tool_calling_accuracy": check_stats(results, "tools"),
        "extraction": extraction_prf(results),
        "rules": rules_prf(results),
        "hallucination": hallucination_rate(results),
        "consistency": consistency(results),
        "latency": latency(results),
        "usage": tokens_and_cost(results),
        "by_suite": group(results, "suite"),
        "by_category": group(results, "category"),
        "by_severity": group(results, "severity"),
        "by_difficulty": group(results, "difficulty"),
    }

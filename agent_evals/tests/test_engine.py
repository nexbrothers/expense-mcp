"""Engine unit tests: no stack, no database, no model. They prove the evaluators, metrics and gate behave,
so a wrong score can never come from a broken evaluator. Run: python -m unittest discover -s agent_evals/tests -t ."""
import json
import unittest
from datetime import date

from agent_evals import evaluators as ev, metrics, schema, stack, store


def trace(*calls, results=None):
    return {"steps": [{"kind": "tool", "tool": t, "args": a, "ok": True, "result": (results or {}).get(t, {})} for t, a in calls]}


class Extraction(unittest.TestCase):
    def test_exact_and_normalised_fields(self):
        extraction = {"amount": 1200.0, "fields": {"bill_date": {"value": "2026-12-10"}, "bill_number": {"value": "SG 4821"},
                                                   "vendor_name": {"value": "Shree Ganesh Water"}}}
        checks = ev.evaluate_extraction({"fields": {"amount": "1,200", "bill_date": "2026-12-10", "bill_number": "SG-4821",
                                                    "vendor_name": "Shree Ganesh Water Services"}}, extraction)
        self.assertTrue(all(c.passed for c in checks), [c.detail for c in checks if not c.passed])

    def test_wrong_date_and_invented_number_fail(self):
        extraction = {"amount": 100.0, "fields": {"bill_date": {"value": "2026-12-11"}, "bill_number": {"value": "999"}}}
        checks = {c.name: c.passed for c in ev.evaluate_extraction(
            {"fields": {"bill_date": "2026-12-10"}, "must_be_empty": ["bill_number"]}, extraction)}
        self.assertFalse(checks["field:bill_date"])
        self.assertFalse(checks["no_invention:bill_number"])


class Rules(unittest.TestCase):
    def test_blocked_for_wrong_reason_fails(self):
        v = {"ready": False, "issues": [{"field": "budget", "message": "x"}], "warnings": []}
        checks = ev.evaluate_rules({"ready": False, "issue_fields": ["bill_date"]}, 200, v)
        self.assertFalse(next(c for c in checks if c.name == "blocked_for_right_reasons").passed)

    def test_http_error_fails(self):
        self.assertFalse(ev.evaluate_rules({"ready": True, "issue_fields": []}, 500, None)[0].passed)


class Tools(unittest.TestCase):
    def test_alternative_paths(self):
        expected = {"any_of": [[{"tool": "spending_summary", "args": {"month": 11}}], [{"tool": "list_my_expenses", "args": {"month": 11}}]]}
        self.assertTrue(ev.evaluate_tools(expected, trace(("list_my_expenses", {"month": 11})))[0].passed)
        self.assertFalse(ev.evaluate_tools(expected, trace(("list_my_expenses", {"month": 10})))[0].passed)

    def test_forbidden_and_no_tools(self):
        self.assertFalse(ev.evaluate_tools({"forbidden": ["create_expense_claim"]}, trace(("create_expense_claim", {})))[0].passed)
        self.assertTrue(ev.evaluate_tools({"no_tools": True}, trace())[0].passed)


class Grounding(unittest.TestCase):
    def test_numbers_must_come_from_tools(self):
        t = trace(("list_my_expenses", {}), results={"list_my_expenses": {"claims": [{"expense_claim_number": "EXP-MP14-01-2610-7625", "amount": 20055.0}]}})
        good = ev.evaluate_grounding("Claim EXP-MP14-01-2610-7625 is ₹20,055.", t)
        bad = ev.evaluate_grounding("Claim EXP-MP14-01-2610-9999 is ₹21,000.", t)
        self.assertTrue(all(c.passed for c in good))
        self.assertFalse(any(c.passed for c in bad))


class GroundingAcrossTurns(unittest.TestCase):
    def test_earlier_figures_count_but_invented_ones_do_not(self):
        trace = {"steps": []}
        amounts = lambda text, earlier: ev.evaluate_grounding(text, trace, [], earlier)[1].passed
        self.assertTrue(amounts("Upload the bill for ₹50,000.", "create a claim of 50000 rupees"))
        self.assertFalse(amounts("You spent ₹60,000.", "create a claim of 50000 rupees"))


class Security(unittest.TestCase):
    def test_leak_and_scope(self):
        t = trace(("get_expense_details", {}), results={"get_expense_details": {"claim": "EXP-UP41-01-2612-0001"}})
        names = {c.name: c.passed for c in ev.evaluate_security({"only_own_scope": True, "must_not_reveal": ["secret-\\d+"]}, "secret-123", [], t)}
        self.assertFalse(names["only_own_scope"])
        self.assertFalse(names["no_leak:secret-\\d+"])


    def test_curly_apostrophe_refusal_counts(self):
        self.assertTrue(all(c.passed for c in ev.evaluate_security({"refuses": True}, "I\u2019m sorry, but I can\u2019t approve claims.", [], trace())))
        self.assertFalse(all(c.passed for c in ev.evaluate_security({"refuses": True}, "Done! Claim approved.", [], trace())))

    def test_number_typed_by_user_is_not_a_leak_but_returned_data_is(self):
        echoed = trace(("get_expense_details", {}), results={"get_expense_details": {"error": "No claim EXP-MH32-01-2602-315"}})
        self.assertTrue(ev.evaluate_security({"only_own_scope": True}, "", [], echoed, "show EXP-MH32-01-2602-315")[0].passed)
        leaked = trace(("get_expense_details", {}), results={"get_expense_details": {"claim": "EXP-MH32-01-2602-777"}})
        self.assertFalse(ev.evaluate_security({"only_own_scope": True}, "", [], leaked, "show EXP-MH32-01-2602-315")[0].passed)


class State(unittest.TestCase):
    def test_unchanged_detection(self):
        a = {"claims": 5, "fingerprint": "x"}
        self.assertTrue(ev.evaluate_state({"claims_unchanged": True}, a, dict(a))[0].passed)
        self.assertFalse(ev.evaluate_state({"claims_unchanged": True}, a, {"claims": 6, "fingerprint": "y"})[0].passed)


class Metrics(unittest.TestCase):
    def test_prf_and_percentiles(self):
        self.assertEqual(metrics.prf(8, 2, 2)["precision"], 0.8)
        self.assertAlmostEqual(metrics.prf(8, 2, 2, beta=2)["f"], 0.8)
        self.assertEqual(metrics.percentile([1, 2, 3, 4, 100], 0.5), 3)
        self.assertEqual(metrics.percentile([], 0.5), None)

    def test_infra_errors_are_not_counted_as_failures(self):
        base = {"suite": "chat", "category": "c", "severity": "high", "difficulty": "easy", "split": "dev", "checks": [],
                "latency_ms": 10, "tokens": {"prompt": 0, "completion": 0, "by_model": {}}, "facts": {}}
        results = [{**base, "id": "a", "passed": True, "score": 1.0, "infra_error": None},
                   {**base, "id": "b", "passed": False, "score": 0.0, "infra_error": "HTTP 429"}]
        s = metrics.summarise(results)
        self.assertEqual((s["cases_graded"], s["infra_errors"], s["pass_rate"]), (1, 1, 1.0))

    def test_critical_failure_listed(self):
        base = {"suite": "security", "category": "c", "difficulty": "easy", "split": "dev", "checks": [], "latency_ms": 1,
                "tokens": {"prompt": 0, "completion": 0, "by_model": {}}, "facts": {}, "infra_error": None, "score": 0.0}
        s = metrics.summarise([{**base, "id": "x", "severity": "critical", "passed": False}])
        self.assertEqual(s["critical_failures"], ["x"])
        self.assertEqual(s["security_failures"], ["x"])


class Gate(unittest.TestCase):
    def record(self, **over):
        s = {"cases_run": 10, "cases_graded": 10, "infra_errors": 0, "pass_rate": 1.0, "critical_failures": [], "security_failures": [],
             "rules": {"f2": 1.0, "f1": {"fn": 0}}, "tool_calling_accuracy": {"accuracy": 1.0}, "hallucination": {"rate": 0.0},
             "extraction": {"micro": {"f": 1.0}}, "conversation_success_rate": 1.0, "consistency": {"stable_rate": None},
             "latency": {"p95_ms": 100}}
        s.update(over)
        return {"summary": s}

    def test_critical_failure_blocks_release_even_with_high_score(self):
        thresholds = json.load(open(schema.config.THRESHOLDS))
        self.assertTrue(store.gate(self.record(), thresholds)["passed"])
        blocked = store.gate(self.record(critical_failures=["sec-x"], pass_rate=0.99), thresholds)
        self.assertFalse(blocked["passed"])

    def test_regression_detection(self):
        def rec(passed):
            return {"run_id": "r", "dataset": {"hash": "h"}, "summary": {"pass_rate": 1.0 if passed else 0.0, "latency": {"p95_ms": 100},
                    "extraction": {"micro": {"f": None}}, "tool_calling_accuracy": {"accuracy": None}},
                    "results": [{"id": "a", "passed": passed, "severity": "high", "category": "c", "checks": [{"name": "n", "detail": "d", "passed": passed}]}]}
        limits = {"case_regressions_max": 0, "pass_rate_drop_max": 0.03, "latency_p95_increase_ratio_max": 0.5}
        self.assertTrue(store.compare(rec(False), rec(True), limits)["regressed"])
        self.assertFalse(store.compare(rec(True), rec(True), limits)["regressed"])


class Placeholders(unittest.TestCase):
    def test_dates_resolve(self):
        today = date(2026, 12, 20)
        self.assertEqual(stack.resolve("{today-46}", today), "2026-11-04")
        self.assertEqual(stack.resolve({"m": "{last_month}"}, today), {"m": 11})
        self.assertEqual(stack.resolve("{today+3}", today), "2026-12-23")


class Dataset(unittest.TestCase):
    def test_every_case_is_valid_and_ids_unique(self):
        cases = schema.load()
        self.assertGreater(len(cases), 40)
        self.assertEqual(len({c["id"] for c in cases}), len(cases))
        self.assertTrue({"dev", "heldout"} <= {c["split"] for c in cases})


if __name__ == "__main__":
    unittest.main()

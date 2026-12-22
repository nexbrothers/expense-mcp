"""python -m agent_evals <command>
   run      run cases (filter by suite/category/split/id), repeat, compare with a baseline, apply the release gate
   list     show the datasets
   promote  turn a failed run case into a draft golden case for human review
   baseline mark a run as the baseline
"""
import argparse
import json
import sys
import time

from . import config, report, runners, schema, store


def _gate_and_compare(record, args):
    thresholds = json.loads(config.THRESHOLDS.read_text())
    gate = store.gate(record, thresholds)
    comparison = None
    if args.compare:
        comparison = store.compare(record, store.load(args.compare), thresholds["regression"])
    return gate, comparison


def _overrides(pairs):
    """KEY=VALUE settings for a separate backend instance. Only agent settings may be overridden, so a comparison
    run can change the model or MCP address but can never point the agent at another database."""
    out = {}
    for pair in pairs or []:
        key, _, value = pair.partition("=")
        if not key.startswith(("EXPENSE_AGENT_", "GROQ_")) or key == "EXPENSE_AGENT_SERVICE_SECRET":
            raise SystemExit(f"--env may only set EXPENSE_AGENT_* model/address settings, not {key}")
        out[key] = value
    return out


def cmd_run(args) -> int:
    overrides = _overrides(args.env)
    if overrides:
        from . import stack
        with stack.Instance(overrides, port=8003) as instance:
            return _run(args, instance.base, overrides)
    return _run(args, None, {})


def _run(args, base, overrides) -> int:
    config.require_local()
    cases = schema.load(split=args.split, suites=args.suite, categories=args.category, case_ids=args.case,
                        include_private=not args.public_only)
    if args.limit:
        cases = cases[:args.limit]
    if not cases:
        print("No cases match.")
        return 2
    print(f"Running {len(cases)} cases x {args.repeat} against {base or config.BASE_URL}", flush=True)
    ctx = runners.Context(base)
    started, results = time.time(), []
    for round_number in range(args.repeat):
        for index, case in enumerate(cases, 1):
            result = runners.run_case(case, ctx)
            result["repeat"] = round_number + 1
            results.append(result)
            state = "infra" if result["infra_error"] else ("pass" if result["passed"] else "FAIL")
            print(f"  [{round_number + 1}.{index}/{len(cases)}] {state:<5} {case['id']}  {result['latency_ms']} ms"
                  + (f"  ({result['infra_error'][:70]})" if result["infra_error"] else ""), flush=True)
    record = store.build_record(results, cases, {k: v for k, v in vars(args).items() if k != "fn"}, started, args.label)
    record["agent"]["overrides"] = overrides
    path = store.save(record)
    gate, comparison = _gate_and_compare(record, args)
    record["gate"], record["comparison"] = gate, comparison
    path.write_text(json.dumps(record, ensure_ascii=False, indent=1, default=str))
    html_path = path.with_suffix(".html")
    report.write_html(record, html_path, gate, comparison)
    if args.brief:
        _brief(record)
    else:
        print("\n" + report.terminal(record, gate, comparison))
    if args.table and not args.brief:
        print("\nEvery case:")
        for r in record["results"]:
            a = r.get("actual") or {}
            outcome = (f"claim {a['claim_number']} created" if a.get("claim_number")
                       else f"stopped, issues {a['issues']}" if a.get("issues") is not None else "")
            print(f"  {'PASS' if r['passed'] else 'FAIL' if not r.get('infra_error') else 'INFRA':<5} {r['id']:<40} {outcome}")
    print(f"\nSaved {path}\nReport {html_path}")
    if args.save_baseline:
        print("Baseline written:", store.set_baseline(record, args.save_baseline))
    if args.gate and (not gate["passed"] or (comparison and comparison["regressed"])):
        return 1
    return 0


def _brief(record) -> None:
    """A clean one-screen result for demos: one line per bill and a short total."""
    s = record["summary"]
    print("\n" + "=" * 100)
    print(f"{'BILL':<12}{'RESULT':<8}{'WHAT HAPPENED':<48}{'IF IT FAILED, WHY'}")
    print("-" * 100)
    for r in record["results"]:
        a = r.get("actual") or {}
        if a.get("claim_number"):
            what = f"claim {a['claim_number']} created"
        elif a.get("issues") is not None:
            what = "not created, flagged: " + (", ".join(a["issues"]) or "unreadable")
        else:
            what = r.get("infra_error") or ""
        bad = next((c for c in r["checks"] if not c["passed"]), None)
        state = "INFRA" if r.get("infra_error") else "PASS" if r["passed"] else "FAIL"
        print(f"{r['id'].split('-')[-1]:<12}{state:<8}{what[:46]:<48}{(bad['detail'][:60] if bad else '')}")
    print("=" * 100)
    created = sum(1 for r in record["results"] if (r.get("actual") or {}).get("claim_number"))
    print(f"{s['passed']} of {s['cases_graded']} bills fully correct ({(s['pass_rate'] or 0) * 100:.0f}%) | "
          f"{created} claims created, {s['cases_graded'] - created} stopped | "
          f"median time per bill {round((s['latency']['p50_ms'] or 0) / 1000)} s")
    print("PASS = AI read every value correctly and the system did the right thing with the claim.")



def cmd_list(args) -> int:
    cases = schema.load(include_private=True)
    print(f"dataset {schema.version_info()['name']}#{schema.fingerprint(cases)}  {len(cases)} cases")
    from collections import Counter
    for key in ("suite", "split", "severity"):
        print(f"  by {key}:", dict(Counter(c[key] for c in cases)))
    for c in cases:
        print(f"  {c['id']:<44} {c['suite']:<10} {c['category']:<22} {c['severity']:<9} {c['split']}")
    return 0


def cmd_promote(args) -> int:
    """Draft a golden case from a failure. It is written to datasets/candidates/ and is NOT used until a human
    reviews the expected answer and moves it into the dataset."""
    record = store.load(args.run)
    match = next((r for r in record["results"] if r["id"] == args.case), None)
    if not match:
        print("Case not found in that run.")
        return 2
    folder = config.DATASETS / "candidates"
    folder.mkdir(exist_ok=True)
    draft = {"id": f"cand-{args.case}-{record['run_id']}", "suite": match["suite"], "category": match["category"],
             "severity": match["severity"], "split": "dev", "input": {"REVIEW": "copy the real input here"},
             "expected": {"REVIEW": "a human must write the correct expected outcome"},
             "observed_failure": [c for c in match["checks"] if not c["passed"]], "observed_actual": match.get("actual")}
    (folder / f"{draft['id']}.json").write_text(json.dumps(draft, indent=1, ensure_ascii=False, default=str))
    print("Draft written to", folder / f"{draft['id']}.json", "- review, complete and move into a dataset file.")
    return 0


def cmd_baseline(args) -> int:
    print("Baseline written:", store.set_baseline(store.load(args.run), args.name))
    return 0


def cmd_merge(args) -> int:
    """Compose one record from several runs: the last run that contains a case supplies its result. Used when a long
    suite cannot finish in one go (model quota) or after re-running only the cases that changed."""
    import time as _time
    results, provenance = {}, {}
    for ref in args.runs:
        record = store.load(ref)
        for r in record["results"]:
            if r.get("infra_error") or r["id"] in args.exclude:
                continue
            results[r["id"]] = r
            provenance[r["id"]] = record["run_id"]
    cases = [c for c in schema.load() if c["id"] in results]
    merged = store.build_record(list(results.values()), cases, {"merged_from": args.runs, "excluded": args.exclude},
                                _time.time(), args.label or "merged")
    merged["agent"]["provenance"] = provenance
    models = sorted({m for r in results.values() for m in (r.get("tokens") or {}).get("by_model", {})})
    merged["agent"]["models"] = models
    path = store.save(merged)
    gate = store.gate(merged, json.loads(config.THRESHOLDS.read_text()))
    merged["gate"], merged["comparison"] = gate, None
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=1, default=str))
    report.write_html(merged, path.with_suffix(".html"), gate, None)
    print(report.terminal(merged, gate, None))
    if args.save_baseline:
        print("Baseline written:", store.set_baseline(merged, args.save_baseline))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="agent_evals")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--suite", nargs="*", choices=sorted(schema.SUITES))
    run.add_argument("--category", nargs="*")
    run.add_argument("--case", nargs="*")
    run.add_argument("--split", choices=schema.SPLITS, default="")
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--limit", type=int, default=0)
    run.add_argument("--compare", default="", help="baseline name or run id")
    run.add_argument("--save-baseline", default="", metavar="NAME")
    run.add_argument("--gate", action="store_true", help="exit 1 if the release gate or the baseline comparison fails")
    run.add_argument("--public-only", action="store_true", help="ignore private (real bill) cases")
    run.add_argument("--label", default="")
    run.add_argument("--brief", action="store_true", help="short clean result for demos")
    run.add_argument("--table", action="store_true", help="print one line per case at the end (good for demos)")
    run.add_argument("--env", nargs="*", metavar="KEY=VALUE",
                     help="run against a separate agent service and backend with these agent settings, e.g. EXPENSE_AGENT_TOOL_MODEL=openai/gpt-oss-20b")
    run.set_defaults(fn=cmd_run)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    promote = sub.add_parser("promote")
    promote.add_argument("run")
    promote.add_argument("case")
    promote.set_defaults(fn=cmd_promote)
    baseline = sub.add_parser("baseline")
    baseline.add_argument("run")
    baseline.add_argument("--name", default="main")
    baseline.set_defaults(fn=cmd_baseline)
    merge = sub.add_parser("merge")
    merge.add_argument("runs", nargs="+")
    merge.add_argument("--exclude", nargs="*", default=[])
    merge.add_argument("--label", default="")
    merge.add_argument("--save-baseline", default="", metavar="NAME")
    merge.set_defaults(fn=cmd_merge)
    args = parser.parse_args(argv)
    return args.fn(args)

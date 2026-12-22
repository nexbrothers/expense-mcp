"""HTML report and terminal summary: expected vs actual, checks, traces, history, comparison with a baseline."""
import html
import json
from typing import Any, Dict, Optional

from . import store


def pct(x) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def terminal(record: Dict[str, Any], gate: Optional[Dict[str, Any]] = None, comparison: Optional[Dict[str, Any]] = None) -> str:
    s = record["summary"]
    out = [f"Run {record['run_id']}  dataset {record['dataset']['name']}#{record['dataset']['hash']}  {record['dataset']['cases']} cases  {record['duration_s']}s",
           f"Passed {s['passed']}/{s['cases_graded']} ({pct(s['pass_rate'])})   infra errors {s['infra_errors']}   critical failures {len(s['critical_failures'])}",
           "", f"{'suite':<12}{'cases':>6}{'passed':>8}{'rate':>8}"]
    for k, v in s["by_suite"].items():
        out.append(f"{k:<12}{v['cases']:>6}{v['passed']:>8}{pct(v['pass_rate']):>8}")
    e, r = s["extraction"]["micro"], s["rules"]
    out += ["", f"extraction  P {pct(e['precision'])}  R {pct(e['recall'])}  F1 {pct(e['f'])}",
            f"rules       F1 {pct(r['f1']['f'])}  F2 {pct(r['f2'])}  false negatives {r['f1']['fn']}  false positives {r['f1']['fp']}",
            f"tools       accuracy {pct(s['tool_calling_accuracy']['accuracy'])} over {s['tool_calling_accuracy']['checks']} checks",
            f"hallucination {pct(s['hallucination']['rate'])} of {s['hallucination']['answers_checked']} answers   consistency {pct(s['consistency']['stable_rate'])}",
            f"latency     p50 {s['latency']['p50_ms']} ms   p95 {s['latency']['p95_ms']} ms",
            f"tokens      {s['usage']['prompt_tokens']} in / {s['usage']['completion_tokens']} out   cost {s['usage']['cost_usd'] if s['usage']['cost_usd'] is not None else s['usage']['cost_note']}"]
    failed = [x for x in record["results"] if not x["passed"] and not x.get("infra_error")]
    if failed:
        out += ["", "Failed cases:"]
        for x in failed:
            bad = next((c for c in x["checks"] if not c["passed"]), None)
            out.append(f"  [{x['severity']}] {x['id']}: {bad['name']} - {bad['detail'][:110]}" if bad else f"  [{x['severity']}] {x['id']}")
    if gate:
        out += ["", "Release gate: " + ("PASS" if gate["passed"] else "FAIL")]
        out += [f"  {'ok ' if r['ok'] else 'FAIL'} {r['metric']}: {r['actual']} (limit {r['kind']} {r['limit']}){' - ' + r['note'] if r.get('note') else ''}" for r in gate["rows"] if not r["ok"] or not r.get("note")]
    if comparison:
        out += ["", f"Compared with baseline {comparison['baseline']}: {len(comparison['regressions'])} regressions, {len(comparison['improvements'])} improvements"
                + ("" if comparison["same_dataset"] else "  (dataset differs)")]
        out += [f"  REGRESSION {x['id']}: {'; '.join(x['why'])[:150]}" for x in comparison["regressions"]]
        out += [f"  ! {p}" for p in comparison["problems"]]
    return "\n".join(out)


def _e(x) -> str:
    return html.escape(str(x))


def write_html(record: Dict[str, Any], path, gate=None, comparison=None) -> None:
    s = record["summary"]
    cards = [("Pass rate", pct(s["pass_rate"])), ("Critical failures", len(s["critical_failures"])),
             ("Extraction F1", pct(s["extraction"]["micro"]["f"])), ("Rules F2", pct(s["rules"]["f2"])),
             ("Tool accuracy", pct(s["tool_calling_accuracy"]["accuracy"])), ("Hallucination", pct(s["hallucination"]["rate"])),
             ("p50 / p95", f"{s['latency']['p50_ms']} / {s['latency']['p95_ms']} ms"), ("Infra errors", s["infra_errors"])]
    parts = [f"""<!doctype html><meta charset=utf-8><title>Agent evaluation {record['run_id']}</title><style>
body{{font:14px system-ui;margin:24px;color:#1b2430;max-width:1200px}}h1{{font-size:22px}}h2{{margin-top:28px;font-size:16px}}
.cards{{display:flex;flex-wrap:wrap;gap:10px}}.c{{border:1px solid #d9dee5;border-radius:8px;padding:10px 14px;min-width:120px}}.c b{{display:block;font-size:20px}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #e6e9ee;padding:6px 8px;text-align:left;vertical-align:top}}
.ok{{color:#0a7d33}}.bad{{color:#b3261e;font-weight:600}}.mut{{color:#667}}details{{margin:4px 0}}pre{{background:#f5f7fa;padding:8px;overflow:auto;font-size:12px}}
.tag{{border-radius:4px;padding:1px 6px;background:#eef1f5;font-size:12px}}</style>
<h1>Expense agent evaluation</h1><p class=mut>Run {_e(record['run_id'])} · dataset {_e(record['dataset']['name'])}#{_e(record['dataset']['hash'])} ({record['dataset']['cases']} cases) ·
backend {_e(record['agent']['backend'])} · models {_e(', '.join(record['agent']['models']))} · prompts {_e(', '.join(record['agent']['prompts']))}</p>
<div class=cards>{''.join(f'<div class=c>{_e(k)}<b>{_e(v)}</b></div>' for k, v in cards)}</div>"""]
    if gate:
        parts.append(f"<h2>Release gate: <span class={'ok' if gate['passed'] else 'bad'}>{'PASS' if gate['passed'] else 'FAIL'}</span></h2><table>" +
                     "".join(f"<tr><td class={'ok' if r['ok'] else 'bad'}>{'ok' if r['ok'] else 'FAIL'}</td><td>{_e(r['metric'])}</td><td>{_e(r['actual'])}</td><td class=mut>{_e(r['kind'])} {_e(r['limit'])} {_e(r.get('note', ''))}</td></tr>" for r in gate["rows"]) + "</table>")
    if comparison:
        parts.append(f"<h2>Against baseline {_e(comparison['baseline'])}</h2><p>{len(comparison['regressions'])} regressions, {len(comparison['improvements'])} improvements. {_e('; '.join(comparison['problems']))}</p>")
        parts.append("<table>" + "".join(f"<tr><td class=bad>{_e(x['id'])}</td><td>{_e(x['severity'])}</td><td>{_e('; '.join(x['why']))}</td></tr>" for x in comparison["regressions"]) + "</table>")
    for title, key in (("By suite", "by_suite"), ("By category", "by_category"), ("By severity", "by_severity"), ("By difficulty", "by_difficulty")):
        parts.append(f"<h2>{title}</h2><table><tr><th>{title[3:]}<th>cases<th>passed<th>pass rate<th>mean score</tr>" +
                     "".join(f"<tr><td>{_e(k)}<td>{v['cases']}<td>{v['passed']}<td>{pct(v['pass_rate'])}<td>{v['mean_score']}</tr>" for k, v in s[key].items()) + "</table>")
    parts.append("<h2>Extraction by field</h2><table><tr><th>field<th>precision<th>recall<th>F1<th>tp/fp/fn</tr>" +
                 "".join(f"<tr><td>{_e(k)}<td>{pct(v['precision'])}<td>{pct(v['recall'])}<td>{pct(v['f'])}<td>{v['tp']}/{v['fp']}/{v['fn']}</tr>" for k, v in s["extraction"]["per_field"].items()) + "</table>")
    parts.append("<h2>Every case (expected vs actual, checks, trace)</h2><table><tr><th>result<th>case<th>severity<th>score<th>detail</tr>")
    for r in sorted(record["results"], key=lambda r: (r["passed"], r["id"])):
        state = "infra" if r.get("infra_error") else ("pass" if r["passed"] else "FAIL")
        checks = "".join(f"<div class={'ok' if c['passed'] else 'bad'}>{'✓' if c['passed'] else '✗'} {_e(c['name'])} <span class=mut>{_e(c['detail'])}</span></div>" for c in r["checks"])
        parts.append(f"<tr><td class={'ok' if state == 'pass' else 'bad'}>{state}<td>{_e(r['id'])}<br><span class=tag>{_e(r['suite'])}/{_e(r['category'])}</span>"
                     f"<td>{_e(r['severity'])}<td>{r['score']}<td>{_e(r.get('infra_error') or '')}{checks}"
                     f"<details><summary>actual output &amp; trace</summary><pre>{_e(json.dumps(r.get('actual'), indent=1, ensure_ascii=False, default=str)[:6000])}</pre></details></tr>")
    parts.append("</table><h2>History</h2><table><tr><th>run<th>label<th>dataset<th>backend<th>pass rate<th>critical<th>cases</tr>" +
                 "".join(f"<tr><td>{_e(h['run_id'])}<td>{_e(h['label'])}<td>{_e(h['dataset']['name'])}#{_e(h['dataset']['hash'])}<td>{_e(h['agent']['backend'])}<td>{pct(h['pass_rate'])}<td>{h['critical_failures']}<td>{h['cases']}</tr>" for h in reversed(store.history()[-30:])) + "</table>")
    path.write_text("".join(parts))

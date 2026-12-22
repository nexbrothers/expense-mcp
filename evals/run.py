"""Accuracy test of the running Opera expense agent on real bills.

    python evals/run.py            # send every bill to the local agent, then write the scorecard
    python evals/run.py --report   # rebuild the scorecard from the last run, no model calls

Each bill goes through the normal upload path (local backend, MCP, models). Nothing is submitted
as a claim. Correct answers are in evals/cases.json.
"""
import base64
import html
import io
import json
import sys
import time
import uuid
from datetime import date, datetime
from pathlib import Path

import requests
from passlib.hash import argon2
from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"
ROOT = "http://127.0.0.1:8001/opera-services"  # local only, on purpose
API = f"{ROOT}/v4/opera/expense-agent"
MAX_AGE_DAYS = 45


def login() -> requests.Session:
    env = dict(line.strip().split("=", 1) for line in (HERE.parent / ".env").read_text().splitlines()
               if "=" in line and not line.startswith("#"))
    user = env["DEMO_USER"]
    header = base64.b64encode(json.dumps(
        {"app_version": "1.0", "website_url": "https://opera.bscxpress.com", "client": "web"}).encode()).decode()
    session = requests.Session()
    token = session.get(f"{ROOT}/v1/iam/app-token/fetch-app-token", headers={"data": header}).json()["token"]
    session.headers.update({"x-app-token": token, "originated_by": "opera_backend"})
    hashed = argon2.using(salt=user.encode(), memory_cost=16, time_cost=2, parallelism=1,
                          digest_size=16).hash(env["DEMO_USER_PASSWORD"])
    body = session.post(f"{ROOT}/v1/iam/token/login", json={
        "user_name": base64.b64encode(user.encode()).decode(), "password": hashed,
        "app_name": "Opera App", "client": "web"}).json()
    access = next((v for v in body.values() if isinstance(v, str) and v.startswith("eyJ")), None)
    if not access:
        sys.exit("Demo login failed. Is the local backend running?")
    session.headers["Authorization"] = f"Bearer {access}"
    return session


def analyse(session: requests.Session, path: Path) -> dict:
    """Upload one bill; if the model provider is rate limiting, wait and try again."""
    for attempt in range(4):
        run = _analyse_once(session, path)
        if "HTTP 429" not in str(run.get("error")) or attempt == 3:
            return run
        print("      AI service is rate limiting, waiting 60 seconds...", flush=True)
        time.sleep(60)


def _analyse_once(session: requests.Session, path: Path) -> dict:
    run_id = str(uuid.uuid4())
    started = time.time()
    with path.open("rb") as handle:
        response = session.post(f"{API}/analyze", data={"run_id": run_id}, files={"file": (path.name, handle)})
    if not response.ok:
        return {"status": "failed", "error": response.text[:200]}
    run = {"status": "processing"}
    while run.get("status") == "processing" and time.time() - started < 300:
        time.sleep(2)
        run = session.get(f"{API}/run", params={"run_id": run_id}).json()
    run["seconds"] = round(time.time() - started)
    return run


def run_all(cases: list) -> dict:
    session = login()
    runs = {}
    for index, case in enumerate(cases):
        if index:
            time.sleep(20)  # the model provider limits tokens per minute
        run = analyse(session, HERE / "bills" / case["file"])
        runs[case["file"]] = run
        print(f"{index + 1}/{len(cases)} {case['title']}: {run.get('status')} {run.get('error') or ''}", flush=True)
    record = {"run_on": datetime.now().isoformat(timespec="minutes"), "runs": runs}
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "latest.json").write_text(json.dumps(record, ensure_ascii=False, indent=1))
    return record


def score(case: dict, run: dict, today: date) -> list:
    """One row per check: (name, expected, got, passed)."""
    fields = (run.get("extraction") or {}).get("fields") or {}
    got = {name: entry.get("value") for name, entry in fields.items()}
    validation = run.get("validation") or {}
    flagged = {issue["field"] for issue in validation.get("issues") or []}
    number = str(got.get("bill_number") or "").strip()
    rows = [
        ("Amount", f"Rs {case['amount']:,}", f"Rs {got['amount']:,.0f}" if got.get("amount") else "not read",
         got.get("amount") is not None and abs(float(got["amount"]) - case["amount"]) < 0.01),
        ("Bill date", case["date"], got.get("bill_date") or "not read", got.get("bill_date") == case["date"]),
        ("Bill number", case["bill_number"] or "none on bill", number or "none",
         number == (case["bill_number"] or "")),
    ]
    if case.get("vendor"):
        name = str(got.get("vendor_name") or "")
        rows.append(("Shop name", case["vendor"][0], name or "not read",
                     any(word.lower() in name.lower() for word in case["vendor"])))
    if case.get("types"):
        chosen = (run.get("draft") or {}).get("expense_type")
        rows.append(("Expense type", " or ".join(case["types"]), chosen or "not chosen", chosen in case["types"]))
    old = (today - date.fromisoformat(case["date"])).days > MAX_AGE_DAYS
    if case.get("no_date"):
        rows[1] = ("Bill date", "none on bill", got.get("bill_date") or "none", not got.get("bill_date"))
    else:
        rows.append(("45-day rule", "block" if old else "allow", "block" if "bill_date" in flagged else "allow",
                 bool(validation) and old == ("bill_date" in flagged)))
    if not case["bill_number"]:
        rows.append(("Missing bill number", "stop and ask", "stopped" if "bill_number" in flagged else "not stopped",
                     "bill_number" in flagged))
    return rows


def thumbnail(path: Path) -> str:
    if path.suffix.lower() == ".pdf":
        import fitz

        with fitz.open(path) as document:
            path = io.BytesIO(document[0].get_pixmap().tobytes("png"))
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
        image.thumbnail((520, 700))
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=78)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def report(cases: list, record: dict) -> None:
    run_on = datetime.fromisoformat(record["run_on"])
    totals, cards, flawed, checks = {}, [], 0, []
    for case in cases:
        run = record["runs"].get(case["file"], {})
        rows = score(case, run, run_on.date())
        flawed += run.get("status") == "ready" and not all(row[3] for row in rows)
        for name, _, _, passed in rows:
            group = totals.setdefault(name, [0, 0])
            group[0] += passed
            group[1] += 1
            checks.append(passed)
        body = "".join(
            f"<tr><td>{html.escape(n)}</td><td>{html.escape(str(e))}</td><td>{html.escape(str(g))}</td>"
            f"<td class='{'ok' if p else 'no'}'>{'✓ correct' if p else '✗ wrong'}</td></tr>"
            for n, e, g, p in rows)
        error = f"<p class='no'>{html.escape(run['error'])}</p>" if run.get("error") else ""
        cards.append(
            f"<section><img src='{thumbnail(HERE / 'bills' / case['file'])}' alt='bill'><div>"
            f"<h2>{html.escape(case['title'])}</h2><p>{sum(r[3] for r in rows)} of {len(rows)} checks correct"
            f" · {run.get('seconds', '?')} seconds</p>{error}<table><tr><th>Check</th><th>Correct answer</th>"
            f"<th>AI result</th><th></th></tr>{body}</table></div></section>")
    summary = "".join(f"<tr><td>{html.escape(k)}</td><td>{p} of {t}</td><td>{p * 100 // t}%</td></tr>"
                      for k, (p, t) in totals.items())
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>AI expense accuracy test</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:980px;margin:32px auto;padding:0 16px;color:#1b2430}}
.big{{display:flex;gap:16px;margin:20px 0}} .big div{{flex:1;border:1px solid #d8dee6;border-radius:10px;padding:16px}}
.big b{{display:block;font-size:34px}}
table{{border-collapse:collapse;width:100%;font-size:14px}} td,th{{border-bottom:1px solid #e3e8ee;padding:6px 8px;text-align:left}}
section{{display:flex;gap:20px;border-top:2px solid #d8dee6;padding:20px 0}} img{{width:220px;align-self:flex-start}}
section div{{flex:1}} h2{{font-size:17px;margin:0}} .ok{{color:#0a7a3d}} .no{{color:#b3261e;font-weight:600}}
</style></head><body>
<h1>AI expense accuracy test</h1>
<p>{len(cases)} real bills, run on {run_on:%d %b %Y at %H:%M} through the live agent. No claims were submitted.</p>
<div class="big">
<div><b>{sum(checks) * 100 // len(checks)}%</b>checks correct ({sum(checks)} of {len(checks)})</div>
<div><b>{flawed}</b>bills marked ready but with a mistake (target 0)</div>
<div><b>{len(cases)}</b>bills tested</div>
</div>
<table><tr><th>What was checked</th><th>Correct</th><th>Accuracy</th></tr>{summary}</table>
<p>This is a small sample, so read it as a demonstration, not a guaranteed accuracy rate.</p>
{''.join(cards)}
</body></html>"""
    (RESULTS / "scorecard.html").write_text(page)
    print(f"\n{sum(checks)}/{len(checks)} checks correct, ready but with a mistake: {flawed}")
    for name, (passed, total) in totals.items():
        print(f"  {name}: {passed}/{total}")
    print(f"Scorecard: {RESULTS / 'scorecard.html'}")


if __name__ == "__main__":
    all_cases = json.loads((HERE / "cases.json").read_text())
    saved = RESULTS / "latest.json"
    report(all_cases, json.loads(saved.read_text()) if "--report" in sys.argv else run_all(all_cases))

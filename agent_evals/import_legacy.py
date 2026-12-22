"""Turn the earlier real-bill evaluation sets (evals/cases.json, evals/prod/cases10.json) into private dataset cases.
Real bills never leave the machine: the output goes to datasets/private/, which is git-ignored.
    python -m agent_evals.import_legacy"""
import hashlib
import json

from . import config

SOURCES = [("sample", config.ROOT / "evals" / "cases.json", config.ROOT / "evals" / "bills"),
           ("prod", config.ROOT / "evals" / "prod" / "cases10.json", config.ROOT / "evals" / "prod" / "bills10")]


def main() -> int:
    out, cases = config.DATASETS / "private", []
    out.mkdir(parents=True, exist_ok=True)
    for tag, cases_file, bills in SOURCES:
        if not cases_file.exists():
            continue
        for item in json.loads(cases_file.read_text()):
            path = bills / item["file"]
            if not path.exists():
                continue
            fields, empty = {"amount": item["amount"]}, []
            if item.get("no_date"):
                empty.append("bill_date")
            else:
                fields["bill_date"] = item["date"]
            printed = item.get("printed", item.get("bill_number"))
            if printed:
                fields["bill_number"] = printed
            else:
                empty.append("bill_number")
            expected = {"fields": fields, "must_be_empty": empty, "expense_type_any": item.get("types", []),
                        "is_bill": True, "drop_empty": False}
            if not item.get("no_date"):
                expected["bill_age_rule"] = True
            if not printed:
                expected["missing_bill_number_flag"] = True
            case_id = f"real-{tag}-" + hashlib.sha1(item["file"].encode()).hexdigest()[:8]
            cases.append({"id": case_id, "suite": "extraction", "category": "real_bill", "severity": "high",
                          "difficulty": "hard" if item.get("note") or not printed else "medium",
                          "split": "heldout" if int(case_id[-2:], 16) % 3 == 0 else "dev",
                          "input": {"file": str(path.relative_to(config.ROOT))}, "expected": expected,
                          "criteria": [item.get("note", "")] if item.get("note") else []})
    (out / "extraction_real.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n")
    # The same real bills again, this time taken all the way to claim creation.
    creates = [{**c, "id": c["id"].replace("real-", "create-real-", 1), "suite": "create", "category": "real_bill_creation",
                "expected": {"created": "auto", "fields": c["expected"]["fields"], "must_be_empty": c["expected"]["must_be_empty"],
                             "statuses": ["Pending"], "duplicate_check": True}} for c in cases]
    (out / "create_real.jsonl").write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in creates) + "\n")
    print(f"Wrote {len(cases)} private real-bill cases to {out / 'extraction_real.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

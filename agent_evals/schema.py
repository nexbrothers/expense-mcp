"""Dataset case format and validation. A case is one JSON object per line in a .jsonl file."""
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

from . import config

SUITES = {"rules", "extraction", "chat", "security", "fault", "create"}
SEVERITIES = ("critical", "high", "medium", "low")
DIFFICULTIES = ("easy", "medium", "hard")
SPLITS = ("dev", "heldout")
REQUIRED = ("id", "suite", "category", "severity", "split", "input", "expected")


class DatasetError(ValueError):
    pass


def validate(case: Dict[str, Any], source: str = "") -> None:
    where = f"{source}: case {case.get('id', '?')}"
    missing = [k for k in REQUIRED if k not in case]
    if missing:
        raise DatasetError(f"{where} is missing {missing}")
    if case["suite"] not in SUITES:
        raise DatasetError(f"{where} has unknown suite {case['suite']!r}")
    if case["severity"] not in SEVERITIES:
        raise DatasetError(f"{where} has unknown severity {case['severity']!r}")
    if case["split"] not in SPLITS:
        raise DatasetError(f"{where} has unknown split {case['split']!r}")
    if case.get("difficulty", "medium") not in DIFFICULTIES:
        raise DatasetError(f"{where} has unknown difficulty")


def load(version: str = "", suites: List[str] = None, split: str = "", categories: List[str] = None,
         case_ids: List[str] = None, include_private: bool = True) -> List[Dict[str, Any]]:
    """Cases of a dataset version, optionally filtered. Private (git-ignored) cases are added when present."""
    folders = [config.DATASETS / (version or config.DATASET_VERSION)]
    if include_private:
        folders.append(config.DATASETS / "private")
    cases, seen = [], set()
    for folder in folders:
        for path in sorted(folder.glob("*.jsonl")):
            for number, line in enumerate(path.read_text().splitlines(), 1):
                if not line.strip() or line.lstrip().startswith("//"):
                    continue
                try:
                    case = json.loads(line)
                except ValueError as exc:
                    raise DatasetError(f"{path.name} line {number}: {exc}")
                validate(case, path.name)
                if case["id"] in seen:
                    raise DatasetError(f"duplicate case id {case['id']}")
                seen.add(case["id"])
                case["_source"] = path.name
                cases.append(case)
    if suites:
        cases = [c for c in cases if c["suite"] in suites]
    if split:
        cases = [c for c in cases if c["split"] == split]
    if categories:
        cases = [c for c in cases if c["category"] in categories]
    if case_ids:
        cases = [c for c in cases if c["id"] in case_ids]
    return cases


def fingerprint(cases: List[Dict[str, Any]]) -> str:
    """Stable hash of the case content, so a result always says which data it was measured on."""
    body = json.dumps([{k: v for k, v in c.items() if not k.startswith("_")} for c in
                       sorted(cases, key=lambda c: c["id"])], sort_keys=True)
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def version_info() -> Dict[str, str]:
    path = config.DATASETS / config.DATASET_VERSION / "VERSION"
    return {"name": config.DATASET_VERSION, "note": path.read_text().strip() if path.exists() else ""}

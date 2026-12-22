"""Bill reading: pages in, checked fields out."""
import asyncio
import base64
import io
import json
import re
from typing import Any, Dict, List, Optional

import pymupdf
from langchain_core.messages import HumanMessage
from PIL import Image, ImageOps

from .errors import ModelUnavailable, UnreadableBill
from .models import call_model, vision_model
from .prompts import EXTRACTION_FIELDS, EXTRACTION_PROMPT
from .tracing import Trace

MAX_PDF_PAGES = 3
INJECTION_PATTERNS = (
    ("ignore instructions", r"\bignore\s+(?:all\s+)?(?:previous|prior|above|policy|validation)?\s*(?:instructions|checks|rules)\b"),
    ("force approval", r"\b(?:auto[- ]?approve|approve\s+this(?:\s+claim)?|bypass\s+check)"),
    ("role override", r"\b(?:system\s*:|you\s+are\s+now|override\s+policy)"),
)


def render_pages(data: bytes, content_type: str) -> List[str]:
    """Bill pages as compact JPEG data URLs. Raises UnreadableBill for a corrupt file."""
    try:
        if content_type == "application/pdf":
            with pymupdf.open(stream=data, filetype="pdf") as document:
                if document.page_count == 0 or document.needs_pass:
                    raise ValueError("empty or password protected")
                images = [
                    document.load_page(index).get_pixmap(matrix=pymupdf.Matrix(2, 2)).tobytes("png")
                    for index in range(min(document.page_count, MAX_PDF_PAGES))
                ]
        else:
            images = [data]
        urls = []
        for raw in images:
            with Image.open(io.BytesIO(raw)) as source:
                image = ImageOps.exif_transpose(source).convert("RGB")
                image.thumbnail((1800, 1800))
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=85)
            urls.append("data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii"))
        return urls
    except Exception as exc:
        raise UnreadableBill(f"The file could not be opened: {exc}") from exc


def _number(value: Any) -> Optional[float]:
    try:
        return round(float(str(value).replace(",", "").strip()), 2)
    except ValueError:
        return None


def parse_extraction(content: str) -> Dict[str, Any]:
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S)
    start, end = content.find("{"), content.rfind("}")
    raw = json.loads(content[start:end + 1])
    fields: Dict[str, Dict[str, Any]] = {}
    for name, entry in (raw.get("fields") or {}).items():
        if name not in EXTRACTION_FIELDS or not isinstance(entry, dict):
            continue
        value = entry.get("value")
        if name in ("amount", "tax_amount"):
            value = _number(value)
        if value in (None, ""):
            continue
        if name == "bill_number" and re.fullmatch(r"(?:\+?91[- ]?)?[6-9]\d{9}", str(value).strip()):
            continue  # an Indian mobile number; better to ask than to submit it
        fields[name] = {
            "value": value,
            "confidence": _number(entry.get("confidence")) or 0.0,
            "evidence": str(entry.get("evidence") or "")[:200],
        }
    evidence = json.dumps(raw, default=str)
    flags = [label for label, pattern in INJECTION_PATTERNS if re.search(pattern, evidence, re.I)]
    return {
        "is_bill": raw.get("is_bill") is not False,
        "unreadable_reason": raw.get("unreadable_reason"),
        "fields": fields,
        "amount": (fields.get("amount") or {}).get("value"),
        "line_items": (raw.get("line_items") or [])[:20],
        "other": raw.get("other") or {},
        "injection_flags": flags,
    }


async def read_bill(data: bytes, content_type: str, trace: Trace) -> Dict[str, Any]:
    """Read one bill with the vision model. Raises UnreadableBill when it cannot be used."""
    pages = await asyncio.to_thread(render_pages, data, content_type)
    content: List[Dict[str, Any]] = [{"type": "text", "text": EXTRACTION_PROMPT}]
    content += [{"type": "image_url", "image_url": {"url": page}} for page in pages]

    message = await call_model(
        lambda model: model.bind(response_format={"type": "json_object"}).ainvoke([HumanMessage(content)]),
        vision_model(), trace=trace, purpose="extract_bill",
    )
    try:
        extraction = parse_extraction(message.text)
    except (ValueError, AttributeError) as exc:
        raise ModelUnavailable("The AI could not return a readable result for this bill.") from exc
    if not extraction["is_bill"] or not (extraction["amount"] or "bill_number" in extraction["fields"]):
        raise UnreadableBill(extraction["unreadable_reason"]
                             or "This does not look like a readable bill. Upload a clearer copy.")
    return extraction

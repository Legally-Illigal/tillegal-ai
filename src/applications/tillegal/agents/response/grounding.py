"""Deterministic historical text facts, never proof of current legal applicability.

Free legal paraphrase is not certified here. Only commencement dates explicitly
stated in a cited, hash-checked passage have a constrained paraphrase grammar.
"""

import re
import unicodedata
from datetime import date
from hashlib import sha256

from src.applications.tillegal.agents.query.document import NUMBER, number_key

DATE_TEXT = r"(?:\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4}|\d{1,2}\s+tháng\s+\d{1,2}\s+năm\s+\d{4})"
INSTRUMENT = r"(?:thông tư liên tịch|thông tư|nghị định|nghị quyết|quyết định|bộ luật|luật|pháp lệnh|chỉ thị)"
CODE = r"\d+/(?:19|20)\d{2}/[\wĐđ–—-]+"
SUBJECT = rf"(?:văn bản(?: này)?|{INSTRUMENT}(?: này|(?: số)?\s+{CODE})?)"
SOURCE_DATE = re.compile(
    rf"(?P<subject>{INSTRUMENT}(?: này|(?: số)?\s+{CODE})?)\s+có\s+hiệu\s+lực"
    rf"(?:\s+thi\s+hành)?\s+(?:kể\s+)?từ\s+(?:ngày\s+)?(?P<date>{DATE_TEXT})",
    re.I,
)
CLAIM_DATE = re.compile(
    rf"(?:theo (?:nội dung văn bản|văn bản|nguồn trích dẫn),?\s+)?"
    rf"(?P<subject>{SUBJECT})\s+(?:bắt đầu\s+)?có hiệu lực(?: thi hành)?\s+"
    rf"(?:kể\s+)?từ\s+(?:ngày\s+)?(?P<date>{DATE_TEXT})[.!]?",
    re.I,
)
CLAIM_DATE_ALT = re.compile(
    rf"ngày (?:bắt đầu )?hiệu lực của (?P<subject>{SUBJECT})\s+(?:là|:)\s*"
    rf"(?:ngày\s+)?(?P<date>{DATE_TEXT})[.!]?",
    re.I,
)


def calendar_date(text):
    values = [int(v) for v in re.findall(r"\d+", text)]
    try:
        day, month, year = values
        return date(year, month, day).isoformat()
    except (ValueError, TypeError):
        return None


def remove_unsupported_commencement(value, summary_input):
    """Remove standalone law-date sentences; never invent a supporting citation."""
    from copy import deepcopy

    result = deepcopy(value)
    native = summary_input.get("carrier", {}).get("adapted", {}).get("evidence_map", {})
    for unit in result.get("units", []):
        if any(native.get(eid, {}).get("native", {}).get("document_binding") for eid in unit["evidence_ids"]):
            continue  # retain the stricter historical-document contract
        sentences = re.split(r"(?<=[.!?])\s+", unit["text"])
        kept = []
        for sentence in sentences:
            if CLAIM_DATE.fullmatch(sentence) or CLAIM_DATE_ALT.fullmatch(sentence):
                entries = [(eid, native[eid]["native"]) for eid in unit["evidence_ids"] if eid in native]
                if not commencement_support(sentence, entries):
                    continue
            kept.append(sentence)
        unit["text"] = " ".join(kept)
    result["units"] = [u for u in result.get("units", []) if u["text"].strip()]
    if not result["units"]:
        result["abstain"] = True
        result["limitations"] = [*result.get("limitations", []), "Chưa có đoạn trích hỗ trợ ngày hiệu lực được nêu."]
    return result


def matching_subject(subject, native):
    binding = native.get("document_binding") or {}
    if not binding:
        attributes = native.get("source_metadata", {}).get("document_attributes", {})
        binding = {
            "document_number": attributes.get("docNum"),
            "document_type": (attributes.get("docType") or {}).get("name"),
        }
    expected = number_key(binding.get("document_number"))
    codes = [number_key(m.group()) for m in NUMBER.finditer(subject)]
    if codes and any(code != expected for code in codes):
        return False
    kind = re.match(INSTRUMENT, subject, re.I)
    return not kind or kind.group().casefold() == (binding.get("document_type") or "").casefold()


def commencement_support(text, entries):
    normalized = " ".join(unicodedata.normalize("NFC", text).casefold().split())
    claim = CLAIM_DATE.fullmatch(normalized) or CLAIM_DATE_ALT.fullmatch(normalized)
    if not claim:
        return None
    value = calendar_date(claim["date"])
    if value is None:
        return None
    facts = []
    for eid, native in entries:
        content = native["content"]
        if sha256(content.encode()).hexdigest() != native["content_sha256"]:
            continue
        if not matching_subject(claim["subject"], native):
            continue
        # Flat dates must not suppress a separately scoped exception or an amendment.
        if re.search(r"\b(?:trừ|riêng|ngoại trừ|ngoại lệ)\b", content, re.I):
            continue
        statements = []
        for m in SOURCE_DATE.finditer(content):
            boundary = max(
                content.rfind(".", 0, m.start()), content.rfind("\n", 0, m.start()), content.rfind(">", 0, m.start())
            )
            prefix = content[boundary + 1 : m.start()]
            suffix = re.split(r"[.;\n]", content[m.end() :], maxsplit=1)[0]
            # A quoted example, a negated assertion or an amendment instruction
            # must not become the instrument's own commencement statement.
            if not re.fullmatch(r"[\s\d().:\-–—]*", prefix):
                continue
            if re.search(r"\b(?:nếu|khi|đối với|trong trường hợp|với điều kiện)\b", prefix + " " + suffix, re.I):
                continue
            if matching_subject(m["subject"], native):
                statements.append(m)
        dates = {calendar_date(m["date"]) for m in statements}
        if dates != {value}:
            continue
        for m in statements:
            facts.append(
                {
                    "kind": "HISTORICAL_COMMENCEMENT_TEXT",
                    "value": value,
                    "evidence_id": eid,
                    "source_document_id": native["source_document_id"],
                    "chunk_id": native["retrieval_chunk_id"],
                    "content_sha256": native["content_sha256"],
                    "quote": m.group(),
                    "start": m.start(),
                    "end": m.end(),
                    "legal_validity": "UNVERIFIED",
                }
            )
    return facts or None

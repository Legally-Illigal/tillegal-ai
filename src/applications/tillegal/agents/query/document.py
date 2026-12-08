"""Conservative document-identity requests, distinct from advice under current law."""

import re
import unicodedata
from dataclasses import dataclass

NUMBER = re.compile(r"(?<![\w/])\d+\s*/\s*(?:19|20)\d{2}\s*/\s*[\wĐđ–—-]+(?![\w/–—-])", re.I)
TYPE = r"thông tư(?: liên tịch)?|nghị định|quyết định|nghị quyết|bộ luật|luật|pháp lệnh|chỉ thị"


def text_key(value):
    return " ".join(unicodedata.normalize("NFC", value or "").casefold().split())


def number_key(value):
    value = re.sub(r"\s+", "", text_key(value).replace("–", "-").replace("—", "-"))
    match = re.fullmatch(r"(\d+)/((?:19|20)\d{2})/([\wđ-]+)", value)
    return f"{int(match[1])}/{match[2]}/{match[3]}" if match else None


@dataclass(frozen=True)
class DocumentTarget:
    number: str
    document_type: str
    authority: str | None = None


def document_question(question):
    """Return target, ordered purposes and bare-identity flag; never infer a replacement."""
    original = unicodedata.normalize("NFC", question).strip()
    matches = list(NUMBER.finditer(original))
    if len(matches) != 1:
        return None
    match = matches[0]
    prefix = re.search(r"\b(" + TYPE + r")\s+(?:số\s+)?$", original[: match.start()], re.I)
    if prefix is None:
        return None
    # Provision-level lookup and user-scenario advice retain the existing path.
    if re.search(r"\b(?:điều|khoản|điểm)\s+(?:\d+|[a-zđ]\b)", original, re.I) and not re.search(
        r"nội dung|tóm tắt", original, re.I
    ):
        return None
    tail = original[match.end() :].strip()
    authority = None
    authority_match = re.match(
        r"^của\s+(.+?)(?=\s+(?:còn|có(?: còn)?|hết|đã|nội dung|văn bản|được thay|hiệu lực)|[?;,.]|$)", tail, re.I
    )
    if authority_match:
        authority = authority_match[1].strip()
        tail = tail[authority_match.end() :].strip()
    target = DocumentTarget(match.group(), text_key(prefix[1]), text_key(authority) if authority else None)
    before = original[: prefix.start()].strip(" :;,.?")
    bare = not before and not tail.strip(" :;,.?")
    # A current-law application to a scenario is not a request about the document itself.
    if re.search(
        r"(?:áp dụng cho|trường hợp của tôi|tôi có được|tư vấn|quy định hiện hành|hiện nay|hôm nay|bây giờ)",
        original,
        re.I,
    ):
        return None
    goals = []
    if re.search(r"(?:còn|hết|có)\s+hiệu lực|tình trạng hiệu lực|còn áp dụng", original, re.I):
        goals.append("status")
    if re.search(r"nội dung|tóm tắt|văn bản này (?:nói|quy định)", original, re.I):
        goals.append("content")
    if re.search(r"văn bản (?:nào )?thay thế|được thay thế|thay thế bởi", original, re.I):
        goals.append("replacement")
    return target, goals, bare


def document_plan(plan):
    parsed = document_question(plan["original"])
    if parsed is None:
        return plan
    target, goals, bare = parsed
    if bare:
        return {**plan, "clarification": "Bạn muốn xem nội dung, hỏi hiệu lực hay tìm văn bản thay thế?"}
    if not goals or plan["clarification"]:
        return plan
    identity = f"{target.document_type} {target.number}"
    if target.authority:
        identity += f" của {target.authority}"
    # Resolve the original source before any related/replacement request. A second
    # objective is a search need, not an asserted relationship between documents.
    identity_goal = (
        " / ".join(
            {"status": "hiệu lực được nguồn báo cáo", "content": "nội dung văn bản"}[g]
            for g in goals
            if g != "replacement"
        )
        or "định danh văn bản gốc"
    )
    issues = [f"{identity}: {identity_goal}; mục tiêu: {plan['original']}"]
    queries = [{"text": issues[0], "purpose": "document_lookup"}]
    if "replacement" in goals:
        issues.append(f"Tìm chứng cứ văn bản thay thế {identity}")
        queries.append({"text": issues[1], "purpose": "related_document"})
    citations = list(plan["citations"])
    if not any(c["kind"] == "document" for c in citations):
        span = NUMBER.search(unicodedata.normalize("NFC", plan["original"]).strip())
        citations.append(
            {
                "kind": "document",
                "text": span.group(),
                "start": span.start(),
                "end": span.end(),
                "source": "user_supplied_unverified",
            }
        )
    return {
        **plan,
        "intent": "legal_question",
        "issues": issues,
        "subqueries": queries,
        "citations": citations,
        "search_objectives": [{"query_index": i, "issue_indices": [i]} for i in range(len(issues))],
        "planning_warnings": [
            *plan["planning_warnings"],
            "DOCUMENT_STATUS_IS_REPORTED_METADATA_ONLY",
            *(["REPLACEMENT_RELATION_REQUIRES_EVIDENCE"] if "replacement" in goals else []),
        ],
    }

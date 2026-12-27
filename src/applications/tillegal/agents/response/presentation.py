"""Unbound answer presentation; never rewrite a Summary snapshot or legal evidence."""

import re
from copy import deepcopy

from .renderer import readable_limitations, safe_source_url, sanitize_user_text, source_location, source_scope


def answer_text(summary):
    """Factor a known repeated condition lead-in only in the unbound display."""
    draft = sanitize_user_text(summary.get("answer_draft") or "") if summary.get("answer_draft") else None
    claims = summary.get("claims", [])
    if len(claims) < 2 or any(
        c.get("source_metadata", {}).get("document_lookup_scope") for c in summary.get("citations", [])
    ):
        return draft
    prefix = re.compile(r"^Nhãn hiệu được bảo hộ nếu đáp ứng (?:các điều kiện sau đây|điều kiện):\s*")
    scope = claims[0].get("issue_ids")
    known = {c["citation_id"] for c in summary.get("citations", [])}
    original, items = [], []
    for claim in claims:
        text = claim.get("text", "")
        match = prefix.match(text)
        refs = claim.get("citation_ids", [])
        if (
            not match
            or not text[match.end() :].strip()
            or not scope
            or claim.get("issue_ids") != scope
            or claim.get("statement_type") != "source_statement"
            or not refs
            or not set(refs) <= known
        ):
            return draft
        markers = " ".join("[" + ref + "]" for ref in refs)
        original.append(text + " " + markers)
        items.append("- " + text[match.end() :] + " " + markers)
    # Fallback if another formatter/revision changed the bound text shape.
    if draft != "\n\n".join(original):
        return draft
    return "Theo các đoạn nguồn đã dùng, các điều kiện về nhãn hiệu được nêu gồm:\n\n" + "\n\n".join(items)


def citation_basis(citations):
    """One entry per bound citation, even when several cite the same document."""
    lines = []
    for item in citations:
        marker = "[" + item["citation_id"] + "]"
        lines.append(marker + " " + (item.get("title") or "Chưa xác định tên văn bản"))
        location = source_location(item)
        scope = source_scope(item)
        lines.append(
            "; ".join(location)
            if location
            else (("; ".join(scope) + " — " if scope else "") + "chưa xác định điều/khoản/điểm từ dữ liệu nguồn")
        )
        # Keep full source text in the bound citation/API citedText, not the chat body.
        url = safe_source_url(item.get("source_url"))
        lines.append("URL: " + url if url else "URL nguồn chưa có.")
        lines.append("")
    return lines


def answer_limitations(summary):
    """Collapse only repeated missing-condition-list diagnostics for the same named law/scope."""
    projection = deepcopy(summary)
    reports = summary.get("issue_reports", [])
    default_scope = reports[0]["issue_id"] if len(reports) == 1 else None
    # Recognize only these generic condition-list gaps, never arbitrary legal prose.
    prefix = re.compile(r"^\s*(?:issue_id\s*:\s*)?(I:[0-9a-f]+)\s*[:–—-]\s*", re.I)
    generic_gap = re.compile(
        r"chưa đủ (?:khoản/danh sách các điều kiện chung|toàn bộ các khoản quy định về điều kiện chung) "
        r"đối với nhãn hiệu được bảo hộ theo quy định\.?",
        re.I,
    )
    parsed = []
    for raw in summary.get("limitations", []):
        match = prefix.match(raw)
        scope = match.group(1) if match else default_scope
        text = raw[match.end() :].strip() if match else raw.strip()
        parsed.append((raw, scope, bool(generic_gap.fullmatch(text))))
    scopes = {scope for _, scope, eligible in parsed if eligible and scope is not None}
    known = {report["issue_id"] for report in reports}
    inferred = next(iter(scopes)) if len(scopes) == 1 and scopes <= known else None
    generic_seen = set()
    filtered = []
    for raw, scope, eligible in parsed:
        resolved = scope or inferred
        if eligible and resolved is not None:
            if resolved in generic_seen:
                continue
            generic_seen.add(resolved)
        filtered.append(raw)
    seen = set()
    kept = []
    for raw in filtered:
        scoped = re.match(r"^\s*(?:issue_id\s*:\s*)?(I:[0-9a-f]+)\s*[:–—-]\s*", raw, re.I)
        scope = scoped.group(1) if scoped else default_scope
        text = raw[scoped.end() :] if scoped else raw
        normalized = text.casefold()
        articles = tuple(re.findall(r"điều\s+(\d+[a-zđ]?)", normalized))
        documents = tuple(re.findall(r"\b\d+/(?:\d{4}/)?[\wđ-]+(?:/[\wđ-]+)?", normalized))
        years = tuple(re.findall(r"năm\s+(\d{4})", normalized))
        same_gap = (
            scope is not None
            and articles
            and documents
            and "toàn bộ" in normalized
            and "điều kiện" in normalized
            and re.search(r"chưa.*đủ", normalized)
            and re.search(r"khoản|điểm|danh mục", normalized)
            and not re.search(r"ngoại lệ|hiệu lực|mẫu|thời điểm", normalized)
        )
        key = (scope, articles, documents, years)
        if same_gap:
            if key in seen:
                continue
            seen.add(key)
        kept.append(raw)
    projection["limitations"] = kept
    return readable_limitations(projection)

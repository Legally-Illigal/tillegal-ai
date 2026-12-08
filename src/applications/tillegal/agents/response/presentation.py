"""Unbound answer presentation; never rewrite a Summary snapshot or legal evidence."""

import re
from copy import deepcopy

from .renderer import readable_limitations, safe_source_url, source_location, source_scope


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
    seen = set()
    kept = []
    for raw in summary.get("limitations", []):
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

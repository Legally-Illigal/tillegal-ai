"""Code-owned native citations; model supplies units, never URLs or source metadata."""

import re
from copy import deepcopy
from urllib.parse import urlsplit

from .schemas import empty_result, validate_public_output

_INTERNAL_ID_RE = re.compile(
    r"(?:\(\s*)?(?:(?:issue_id|evidence_id|chunk_id)\s*[:=]\s*)?\b[IE]:[0-9a-f]{4,}\b(?:\s*[:–—-])?(?:\s*\))?",
    re.I,
)
_BARE_ISSUE_LABEL_RE = re.compile(r"\bissue_id\s*[:=]?\s*", re.I)


def sanitize_user_text(text: str) -> str:
    """Strip leaked internal issue/evidence IDs without altering legal citations or quotes."""
    if not isinstance(text, str) or not text:
        return text
    if not (_INTERNAL_ID_RE.search(text) or _BARE_ISSUE_LABEL_RE.search(text)):
        return text
    cleaned = _INTERNAL_ID_RE.sub("", text)
    cleaned = _BARE_ISSUE_LABEL_RE.sub("", cleaned)
    cleaned = re.sub(r"\(\s*\)", "", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:?!])", r"\1", cleaned)
    cleaned = re.sub(r"^\s*[:–—-]+\s*", "", cleaned)
    return cleaned.strip()


def render_draft(value, model_output, limitations, context_gaps=None):
    evidence = value["carrier"]["adapted"]["evidence_map"]
    if any(e["native"].get("document_binding") for e in evidence.values()):
        # Recompute at Verify intake too. Free model prose cannot smuggle a legal
        # assertion through limitations or manufacture an applicability conclusion.
        from .adapter import collect_limitations, select_context

        selected, _, _ = select_context(value, value["carrier"]["adapted"]["judge_input"])
        limitations = collect_limitations(value, selected)
        model_output = deepcopy(model_output)
        model_output["limitations"] = [] if model_output["units"] else ["Chưa đủ chứng cứ để kết luận."]
    if value["carrier"]["adapted"]["native_context"].get("schema_version") in {
        "multi-round-packed-v1",
        "multi-round-batched-v1",
        "multi-round-batched-v2",
        "multi-round-batched-v3",
        "multi-round-batched-v4",
    }:
        # Omission/scope limitations are code-owned at generation AND Verify replay.
        from .adapter import collect_limitations, select_context

        selected, _, _ = select_context(value, value["carrier"]["adapted"]["judge_input"])
        limitations = list(dict.fromkeys(limitations + collect_limitations(value, selected)))
    result = empty_result(value, limitations=list(dict.fromkeys(limitations + model_output["limitations"])))
    result["schema_version"] = "2" if value["draft_version"] == 1 else "3"
    prefix = "" if value["draft_version"] == 1 else str(value["draft_version"]) + "_"
    refs = {}
    for unit in model_output["units"]:
        ids = []
        for eid in unit["evidence_ids"]:
            if eid not in refs:
                rid = refs[eid] = "R" + prefix + str(len(refs) + 1)
                native = evidence[eid]["native"]
                result["citations"].append(
                    {
                        "citation_id": rid,
                        "evidence_id": eid,
                        "document_id": native["source_document_id"],
                        "chunk_id": native["retrieval_chunk_id"],
                        "document_version_id": None,
                        "source_url": native["source_url"],
                        "title": native["title"],
                        "issued_on": native["issued_on"],
                        "effective_from": native["effective_from"],
                        "effective_to": native["effective_to"],
                        "temporal_status": "UNKNOWN",
                        "content": native["content"],
                        "content_sha256": native["content_sha256"],
                        "content_representation": "retrieval_chunk_content",
                        "source_metadata": deepcopy(native["source_metadata"]),
                        "chunk_metadata": deepcopy(native["chunk_metadata"]),
                        "exact_citation_verified": None,
                        "citation_status": "CANDIDATE_UNVERIFIED",
                    }
                )
            ids.append(refs[eid])
        clean_text = sanitize_user_text(unit["text"]) or unit["text"]
        result["claims"].append(
            {
                "claim_id": "C" + prefix + str(len(result["claims"]) + 1),
                "text": clean_text,
                "issue_ids": deepcopy(unit["issue_ids"]),
                "citation_ids": ids,
                "origin": "draft",
                **({"statement_type": unit["statement_type"]} if "statement_type" in unit else {}),
            }
        )
        from .grounding import commencement_support

        entries = [
            (eid, evidence[eid]["native"])
            for eid in unit["evidence_ids"]
            if evidence[eid]["native"].get("document_binding")
        ]
        if entries and not any(unit["text"] in e["content"] for _, e in entries):
            support = commencement_support(unit["text"], entries)
            if support:
                result["claims"][-1]["evidence_support"] = support
    if result["claims"]:
        result["status"] = "DRAFT_UNVERIFIED"
        result["answer_draft"] = "\n\n".join(
            c["text"] + " " + " ".join("[" + r + "]" for r in c["citation_ids"]) for c in result["claims"]
        )
    result["issue_reports"] = [
        {
            "issue_id": i["issue_id"],
            "issue_text": i["text"],
            "judge_coverage": next(
                (c["coverage"] for c in value["judge_result"]["issue_checks"] if c["issue_id"] == i["issue_id"]),
                "not_evaluated",
            ),
            "claim_ids": [c["claim_id"] for c in result["claims"] if i["issue_id"] in c["issue_ids"]],
        }
        for i in value["query_plan"]["issues"]
    ]
    result["display_response"] = render_display_response(result)
    return validate_public_output(result)


def source_location(citation):
    """Display stored structural breadcrumb labels only, never references inside body text."""
    metadata = citation.get("chunk_metadata") or {}
    breadcrumb = metadata.get("breadcrumb")
    if not isinstance(breadcrumb, str):
        return []
    labels = []
    for segment in breadcrumb.split(">"):
        match = re.match(
            r"^\s*(Điều\s+\d+[a-zđ]?|Khoản\s+\d+[a-zđ]?|Điểm\s+[a-zđ]|Phụ lục\s+[IVXLC\d]+)(?=\s|:|$)", segment, re.I
        )
        if match:
            labels.append(match.group(1).strip())
    return list(dict.fromkeys(labels))


def safe_source_url(value):
    """Return a plain HTTP(S) URL suitable for a user-facing projection."""
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c in "<>\\" for c in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
            return None
        _ = parsed.port
    except ValueError:
        return None
    return value


def source_scope(citation):
    """Retain known chapter/section navigation without inventing article locators."""
    breadcrumb = (citation.get("chunk_metadata") or {}).get("breadcrumb")
    if not isinstance(breadcrumb, str):
        return []
    labels = []
    for segment in breadcrumb.split(">"):
        match = re.match(
            r"^\s*(Chương\s+(?:[IVXLCDM]+|\d+)|Tiểu mục\s+(?:[IVXLCDM]+|\d+)|Mục\s+(?:[IVXLCDM]+|\d+))(?=\s|[.:–—-]|$)",
            segment,
            re.I,
        )
        if match:
            labels.append(match.group(1).strip())
    return list(dict.fromkeys(labels))


def source_url_line(citation):
    url = safe_source_url(citation.get("source_url"))
    return "   URL: " + url if url else "   URL nguồn chưa có."


def render_sources(citations):
    """Group display only; never merge underlying citation IDs or evidence."""
    groups = {}
    for item in citations:
        # Require a stored document identity; never group unrelated missing IDs.
        key = (
            item.get("document_id") or item["citation_id"],
            item.get("document_version_id"),
            item.get("title"),
            item.get("source_url"),
            item.get("issued_on"),
            item.get("effective_from"),
            item.get("effective_to"),
        )
        groups.setdefault(key, []).append(item)
    lines = []
    for items in groups.values():
        first = items[0]
        title = first.get("title") or "Chưa xác định tên văn bản"
        locations = [source_location(item) for item in items]
        if len(items) > 1 and all(locations):
            common = []
            for labels in zip(*locations):
                if len(set(labels)) != 1:
                    break
                common.append(labels[0])
            tails = [location[len(common) :] for location in locations]
            if common and all(
                not tail or (len(tail) == 1 and tail[0].casefold().startswith("điểm ")) for tail in tails
            ):
                points = list(dict.fromkeys(tail[0].split()[-1] for tail in tails if tail))
                suffix = "; ".join(common) + ("; các điểm " + ", ".join(points) if points else "")
                markers = " ".join("[" + item["citation_id"] + "]" for item in items)
                lines.append(markers + " " + title + " — " + suffix + ".")
                lines.append(source_url_line(first))
                continue
        if len(items) > 1:
            lines.append(title)
        for item, location in zip(items, locations):
            scope = source_scope(item)
            suffix = (
                "; ".join(location)
                if location
                else (("; ".join(scope) + " — " if scope else "") + "chưa xác định điều/khoản/điểm từ dữ liệu nguồn")
            )
            prefix = "   " if len(items) > 1 else ""
            label = "" if len(items) > 1 else title + " — "
            lines.append(prefix + "[" + item["citation_id"] + "] " + label + suffix + ".")
        lines.append(source_url_line(first))
    return lines


def render_display_response(result):
    """Human-readable answer and source list; raw audit fields remain untouched."""
    if result.get("status") == "ERROR":
        return "Chưa thể tạo câu trả lời do lỗi xử lý. Vui lòng thử lại sau."
    draft = sanitize_user_text(result.get("answer_draft") or "")
    lines = [draft or "Chưa có đủ căn cứ để tạo câu trả lời."]
    citations = result.get("citations", [])
    if citations:
        lines += ["", "Nguồn tham khảo"]
        lines += render_sources(citations)
    messages = readable_limitations(result)
    raw_limits = result.get("limitations", [])
    if any("TEMPORAL" in x or "APPLICABILITY" in x for x in raw_limits):
        messages.append("Chưa xác minh đầy đủ hiệu lực và khả năng áp dụng tại thời điểm yêu cầu.")
    if any("EXPERIMENTAL_ONLY" in x for x in raw_limits):
        messages.append("Nguồn dữ liệu hiện được sử dụng trong phạm vi thử nghiệm.")
    if any(x in raw_limits for x in ("LEGAL_VERSION_AND_CONTEXT_NOT_VERIFIED", "NATIVE_CHUNK_NOT_VERIFIED_QUOTE")):
        messages.append("Vị trí nêu theo cấu trúc dữ liệu đã lưu; chưa đối chiếu nguyên văn và toàn bộ ngữ cảnh nguồn.")
    lines += ["", "Giới hạn", "• Đây là bản nháp chưa được kiểm chứng claim và trích dẫn (Verify)."]
    lines += ["• " + message for message in dict.fromkeys(messages)]
    return "\n".join(lines)


def readable_limitations(result):
    """Conservative display-only deduplication; preserve distinct issue/context gaps."""
    reports = result.get("issue_reports", [])
    default_scope = reports[0]["issue_id"] if len(reports) == 1 else None
    entries = []
    generic = "Chưa đủ căn cứ để trả lời toàn bộ vấn đề."
    prefix = re.compile(r"^\s*(?:issue_id\s*:\s*)?(I:[0-9a-f]+)\s*[:–—-]\s*", re.I)
    for raw in result.get("limitations", []):
        match = prefix.match(raw)
        scope = match.group(1) if match else default_scope
        text = raw[match.end() :].strip() if match else raw.strip()
        if re.fullmatch(r"[A-Z0-9_:.-]+", text) or re.match(r"^E:[0-9a-f]+:", text):
            continue
        text = sanitize_user_text(text)
        if not text:
            continue
        duplicate = False
        for previous_scope, previous in entries:
            if text == previous and scope == previous_scope:
                duplicate = True
                break
            # Merge only near-duplicate procedural gaps in a known identical issue.
            procedural = all(any(word in s.casefold() for word in ("thủ tục", "trình tự")) for s in (text, previous))
            left, right = (set(re.findall(r"\w+", s.casefold())) for s in (text, previous))
            shared = len(left & right)
            if (
                scope is not None
                and scope == previous_scope
                and procedural
                and shared >= 6
                and shared / min(len(left), len(right)) >= 0.7
            ):
                duplicate = True
                break
        if not duplicate:
            entries.append((scope, text))
    # Unscoped Judge prose may repeat one scoped model gap. Merge only when
    # exactly one issue matches; ambiguous cross-issue gaps stay visible.
    filtered = []
    for scope, text in entries:
        candidates = set()
        if scope is None and any(w in text.casefold() for w in ("thủ tục", "trình tự")):
            left = set(re.findall(r"\w+", text.casefold()))
            for other_scope, other in entries:
                if other_scope is None or not any(w in other.casefold() for w in ("thủ tục", "trình tự")):
                    continue
                right = set(re.findall(r"\w+", other.casefold()))
                if len(left & right) >= 6 and len(left & right) / min(len(left), len(right)) >= 0.7:
                    candidates.add(other_scope)
        if len(candidates) != 1:
            filtered.append((scope, text))
    entries = filtered
    # A scoped generic warning adds nothing when a specific gap for that issue exists.
    return [
        text
        for scope, text in entries
        if not (
            text == generic
            and scope is not None
            and any(other_scope == scope and other != generic for other_scope, other in entries)
        )
    ]

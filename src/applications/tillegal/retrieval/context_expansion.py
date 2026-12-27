"""Deterministic post-retrieval Sibling and same-document Cross-Reference Expansion."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from uuid import UUID

from pydantic import Field, StrictInt, ValidationError

from src.applications.tillegal.retrieval.contracts import (
    ContractModel,
    RetrievalMode,
    RetrievalResponse,
    UnifiedEvidence,
)
from src.framework.observability.events import log_event

_ARTICLE_PREFIX_RE = re.compile(r"^(?P<prefix>(?:.+?-)?article-(?P<article>\d+[a-z]?))(?:-|$)", re.IGNORECASE)
_CLAUSE_SUFFIX_RE = re.compile(r"-clause-(?P<clause>\d+[a-z]?)$", re.IGNORECASE)
_POINT_SUFFIX_RE = re.compile(r"-clause-(?P<clause>\d+[a-z]?)-point-(?P<point>[a-z0-9]+)$", re.IGNORECASE)

# Match Vietnamese legal citations in ascending specificity so full locators win first.
_FULL_REF_RE = re.compile(
    r"(?:điểm\s+(?P<point>[a-zđ])\s+)?"
    r"(?:khoản\s+(?P<clause>\d+[a-z]?)\s+)?"
    r"Điều\s+(?P<article>\d+[a-z]?|này)\b",
    re.IGNORECASE,
)
# External document guard: "của Luật Sở hữu trí tuệ" or "của Nghị định 65/2023/NĐ-CP"
# (as opposed to "của Luật này" / "của Nghị định này" which IS internal).
_EXTERNAL_FOLLOW_RE = re.compile(
    r"^\s*(?:của\s+)?(?:Luật|Bộ\s+luật|Nghị\s+định|Thông\s+tư|Nghị\s+quyết|Quyết\s+định)(?!\s+này\b)",
    re.IGNORECASE,
)


class ContextExpansionConfig(ContractModel):
    """Strict bounds for deterministic Sibling and Cross-Reference expansion."""

    enabled: bool = True
    sibling_seed_top_n: StrictInt = Field(default=5, ge=0, le=20)
    max_siblings_per_article: StrictInt = Field(default=4, ge=0, le=20)
    cross_ref_seed_top_n: StrictInt = Field(default=5, ge=0, le=20)
    max_cross_ref_chunks_per_ref: StrictInt = Field(default=2, ge=0, le=10)
    max_total_expanded_chunks: StrictInt = Field(default=10, ge=0, le=30)
    max_expanded_chars: StrictInt = Field(default=16_000, ge=500, le=64_000)


@dataclass(frozen=True)
class InternalReference:
    article: str
    clause: str | None = None
    point: str | None = None


def _normalize_point(point: str | None) -> str | None:
    if point is None:
        return None
    lowered = point.strip().lower()
    return "dd" if lowered == "đ" else lowered


def extract_article_prefix(node_id: str | None) -> tuple[str, str] | None:
    """Return (article_prefix, article_number) from a structured legal node_id."""
    if not node_id:
        return None
    match = _ARTICLE_PREFIX_RE.match(node_id.strip())
    if match is None:
        return None
    return match.group("prefix").lower(), match.group("article").lower()


def extract_internal_references(
    text: str,
    current_article: str | None = None,
    *,
    allow_external_guard: bool = True,
) -> tuple[InternalReference, ...]:
    """Extract same-document legal cross-references via lightweight regex."""
    if not text:
        return ()
    refs: list[InternalReference] = []
    seen: set[InternalReference] = set()
    for match in _FULL_REF_RE.finditer(text):
        raw_article = match.group("article").lower()
        if raw_article == "này":
            if not current_article:
                continue
            article = current_article.lower()
        else:
            article = raw_article
            if allow_external_guard:
                tail = text[match.end() : match.end() + 48]
                if _EXTERNAL_FOLLOW_RE.match(tail):
                    continue
        clause = match.group("clause").lower() if match.group("clause") else None
        point = _normalize_point(match.group("point"))
        if point is not None and clause is None:
            point = None
        ref = InternalReference(article=article, clause=clause, point=point)
        if ref not in seen:
            seen.add(ref)
            refs.append(ref)
    return tuple(refs)


def _is_footnote_only(row: dict[str, object]) -> bool:
    content = str(row.get("content") or "")
    body = content.split(" > ")[-1].strip()
    return body.startswith("Chú thích ")


def _clause_sort_key(node_id: str) -> tuple[int, str]:
    match = _CLAUSE_SUFFIX_RE.search(node_id)
    if match:
        digits = re.match(r"(\d+)", match.group("clause"))
        return (int(digits.group(1)) if digits else 9999, match.group("clause"))
    return (9999, node_id)


def select_sibling_rows(
    candidates: tuple[dict[str, object], ...],
    *,
    article_prefix: str,
    seed_node_id: str | None,
    seed_chunk_id: UUID,
    already_seen: set[UUID],
    max_count: int,
) -> list[dict[str, object]]:
    """Select sibling chunks under the same Article, prioritizing top-level clauses (exceptions)."""
    if max_count <= 0:
        return []
    seed_clause_match = _POINT_SUFFIX_RE.search(seed_node_id or "") or _CLAUSE_SUFFIX_RE.search(seed_node_id or "")
    seed_clause = seed_clause_match.group("clause").lower() if seed_clause_match else None

    tier0_clauses: list[dict[str, object]] = []
    tier1_same_clause_points: list[dict[str, object]] = []
    tier2_other_points: list[dict[str, object]] = []
    tier3_article_header: list[dict[str, object]] = []

    for row in candidates:
        try:
            cid = UUID(str(row.get("id")))
        except (ValueError, TypeError):
            continue
        if cid == seed_chunk_id or cid in already_seen:
            continue
        nid = str(row.get("node_id") or "").lower()
        if not (nid == article_prefix or nid.startswith(article_prefix + "-")):
            continue
        if _is_footnote_only(row):
            continue
        suffix = nid[len(article_prefix) :]
        if _CLAUSE_SUFFIX_RE.fullmatch(suffix):
            tier0_clauses.append(row)
        elif seed_clause and suffix.startswith(f"-clause-{seed_clause}-point-"):
            tier1_same_clause_points.append(row)
        elif "-point-" in suffix:
            tier2_other_points.append(row)
        elif nid == article_prefix:
            tier3_article_header.append(row)

    tier0_clauses.sort(
        key=lambda r: (_clause_sort_key(str(r.get("node_id") or "").lower()), int(r.get("ordinal") or 0))
    )
    ordered = tier0_clauses + tier1_same_clause_points + tier2_other_points + tier3_article_header
    return ordered[:max_count]


def select_cross_ref_rows(
    candidates: tuple[dict[str, object], ...],
    *,
    ref: InternalReference,
    already_seen: set[UUID],
    max_count: int,
) -> list[dict[str, object]]:
    """Match rows in the same document satisfying an internal Article/Clause/Point reference."""
    if max_count <= 0:
        return []
    art_pat = re.compile(rf"(?:^|-)article-{re.escape(ref.article)}(?:-|$)", re.IGNORECASE)
    exact_clause_pat = (
        re.compile(rf"(?:^|-)article-{re.escape(ref.article)}-clause-{re.escape(ref.clause)}$", re.IGNORECASE)
        if ref.clause
        else None
    )
    any_clause_pat = (
        re.compile(rf"(?:^|-)article-{re.escape(ref.article)}-clause-{re.escape(ref.clause)}(?:-|$)", re.IGNORECASE)
        if ref.clause
        else None
    )
    exact_point_pat = (
        re.compile(
            rf"(?:^|-)article-{re.escape(ref.article)}-clause-{re.escape(ref.clause)}-point-{re.escape(ref.point)}$",
            re.IGNORECASE,
        )
        if ref.clause and ref.point
        else None
    )
    top_clause_pat = re.compile(rf"(?:^|-)article-{re.escape(ref.article)}-clause-\d+[a-z]?$", re.IGNORECASE)

    exact_matches: list[dict[str, object]] = []
    secondary_matches: list[dict[str, object]] = []

    for row in candidates:
        try:
            cid = UUID(str(row.get("id")))
        except (ValueError, TypeError):
            continue
        if cid in already_seen:
            continue
        nid = str(row.get("node_id") or "").lower()
        if not art_pat.search(nid):
            continue
        if _is_footnote_only(row):
            continue
        if exact_point_pat is not None:
            if exact_point_pat.search(nid):
                exact_matches.append(row)
        elif exact_clause_pat is not None and any_clause_pat is not None:
            if exact_clause_pat.search(nid):
                exact_matches.append(row)
            elif any_clause_pat.search(nid):
                secondary_matches.append(row)
        else:
            if top_clause_pat.search(nid):
                exact_matches.append(row)
            else:
                secondary_matches.append(row)

    return (exact_matches + secondary_matches)[:max_count]


def _patterns_for_ref(ref: InternalReference) -> tuple[str, ...]:
    if ref.clause and ref.point:
        return (f"%article-{ref.article}-clause-{ref.clause}-point-{ref.point}",)
    if ref.clause:
        return (
            f"%article-{ref.article}-clause-{ref.clause}",
            f"%article-{ref.article}-clause-{ref.clause}-%",
        )
    return (
        f"%article-{ref.article}",
        f"%article-{ref.article}-%",
    )


def _score_kind_for_mode(mode: RetrievalMode) -> str:
    return {
        RetrievalMode.BM25: "BM25",
        RetrievalMode.DENSE: "COSINE_SIMILARITY",
        RetrievalMode.HYBRID: "RRF",
    }[mode]


def _build_expanded_evidence(
    row: dict[str, object],
    seed: UnifiedEvidence,
    *,
    mode: RetrievalMode,
    rank: int,
    reason: str,
    ref_label: str | None = None,
) -> UnifiedEvidence | None:
    """Build a SHA-256 verified UnifiedEvidence sharing the verified source metadata of seed."""
    try:
        cid = UUID(str(row["id"]))
        src_id = UUID(str(row["source_document_id"]))
        struct_id = UUID(str(row["document_structure_id"]))
        content = str(row["content"])
        content_sha256 = str(row["content_sha256"])
    except (KeyError, ValueError, TypeError):
        return None
    if src_id != seed.source_document_id:
        return None
    if hashlib.sha256(content.encode("utf-8")).hexdigest() != content_sha256:
        return None
    raw_meta = row.get("metadata")
    chunk_meta: dict[str, object] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    chunk_meta["expansion_reason"] = reason
    chunk_meta["expanded_from_chunk_id"] = str(seed.retrieval_chunk_id)
    if ref_label is not None:
        chunk_meta["expanded_reference"] = ref_label
    try:
        return UnifiedEvidence(
            retrieval_chunk_id=cid,
            source_document_id=seed.source_document_id,
            document_structure_id=struct_id,
            chunk_key=str(row["chunk_key"]),
            content=content,
            content_sha256=content_sha256,
            hash_check="MATCHED_STORED",
            rank=rank,
            raw_score=0.0,
            score_kind=_score_kind_for_mode(mode),
            retrieval_method=mode,
            node_id=str(row["node_id"]) if row.get("node_id") is not None else None,
            block_id=str(row["block_id"]) if row.get("block_id") is not None else None,
            chunk_type=str(row.get("chunk_type") or "text"),
            start_offset=row.get("start_offset") if isinstance(row.get("start_offset"), int) else None,
            end_offset=row.get("end_offset") if isinstance(row.get("end_offset"), int) else None,
            chunk_metadata=chunk_meta,
            source_id=seed.source_id,
            source_record_id=seed.source_record_id,
            source_snapshot_id=seed.source_snapshot_id,
            title=seed.title,
            source_url=seed.source_url,
            language=seed.language,
            issued_on=seed.issued_on,
            effective_from=seed.effective_from,
            effective_to=seed.effective_to,
            effect_status_reported=seed.effect_status_reported,
            usage_policy=seed.usage_policy,
            source_metadata=seed.source_metadata,
            evidence_role=seed.evidence_role,
        )
    except ValidationError:
        return None


def _is_seed_eligible(seed: UnifiedEvidence, response: RetrievalResponse) -> bool:
    """Defense-in-depth eligibility check on policy and effective dates before expanding."""
    if seed.usage_policy not in response.allowed_usage_policies:
        return False
    if seed.effective_from is not None and seed.effective_from > response.as_of_date:
        return False
    if seed.effective_to is not None and seed.effective_to <= response.as_of_date:
        return False
    if seed.issued_on is not None and seed.issued_on > response.as_of_date:
        return False
    return True


async def expand_retrieval_context(
    response: RetrievalResponse,
    chunk_reader: object,
    config: ContextExpansionConfig,
) -> tuple[UnifiedEvidence, ...]:
    """Expand top retrieved chunks with same-Article siblings and same-document cross-references."""
    if not config.enabled or response.status != "OK" or not response.evidence:
        return ()
    finder = getattr(chunk_reader, "find_by_node_patterns", None)
    if finder is None:
        return ()

    primary = response.evidence
    eligible_primary = tuple(item for item in primary if _is_seed_eligible(item, response))
    if not eligible_primary:
        return ()
    seen_ids: set[UUID] = {item.retrieval_chunk_id for item in primary}

    # 1. Plan sibling & cross-reference lookups grouped by source_document_id
    doc_patterns: dict[UUID, list[str]] = {}
    sibling_plans: list[tuple[UnifiedEvidence, str]] = []
    seen_article_keys: set[tuple[UUID, str]] = set()

    for seed in eligible_primary[: config.sibling_seed_top_n]:
        extracted = extract_article_prefix(seed.node_id)
        if extracted is None:
            continue
        prefix, _ = extracted
        article_key = (seed.source_document_id, prefix)
        if article_key in seen_article_keys:
            continue
        seen_article_keys.add(article_key)
        sibling_plans.append((seed, prefix))
        doc_patterns.setdefault(seed.source_document_id, []).extend((prefix, f"{prefix}-%"))

    cross_ref_plans: list[tuple[UnifiedEvidence, InternalReference]] = []
    seen_ref_keys: set[tuple[UUID, InternalReference]] = set()

    # Extract internal references from top chunks' body (excluding breadcrumb prefix)
    for seed in eligible_primary[: config.cross_ref_seed_top_n]:
        extracted = extract_article_prefix(seed.node_id)
        current_art = extracted[1] if extracted else None
        body = seed.content.split(" > ")[-1]
        for ref in extract_internal_references(body, current_art, allow_external_guard=True):
            # Skip self-article refs without specific clause (already covered by sibling expansion)
            if current_art and ref.article == current_art and ref.clause is None:
                continue
            key = (seed.source_document_id, ref)
            if key in seen_ref_keys:
                continue
            seen_ref_keys.add(key)
            cross_ref_plans.append((seed, ref))
            doc_patterns.setdefault(seed.source_document_id, []).extend(_patterns_for_ref(ref))

    # Also resolve explicit Article/Clause references stated directly in the query
    # against the top-ranked distinct document(s) (never inventing new article numbers).
    query_refs = extract_internal_references(response.query_used, None, allow_external_guard=False)
    if query_refs:
        anchor_seeds: list[UnifiedEvidence] = []
        seen_anchor_docs: set[UUID] = set()
        for item in eligible_primary[: config.cross_ref_seed_top_n]:
            if item.source_document_id not in seen_anchor_docs:
                seen_anchor_docs.add(item.source_document_id)
                anchor_seeds.append(item)
                if len(anchor_seeds) >= 2:
                    break
        for anchor_seed in anchor_seeds:
            for ref in query_refs:
                key = (anchor_seed.source_document_id, ref)
                if key in seen_ref_keys:
                    continue
                seen_ref_keys.add(key)
                cross_ref_plans.append((anchor_seed, ref))
                doc_patterns.setdefault(anchor_seed.source_document_id, []).extend(_patterns_for_ref(ref))

    if not doc_patterns:
        return ()

    # 2. Fetch candidate rows per document sequentially to avoid concurrent thread contention
    #    on supabase-py's shared synchronous httpx client.
    rows_by_doc: dict[UUID, tuple[dict[str, object], ...]] = {}
    for doc_id, patterns in doc_patterns.items():
        unique_patterns = tuple(dict.fromkeys(patterns))
        try:
            rows = await finder(doc_id, unique_patterns, limit=150)
            rows_by_doc[doc_id] = tuple(rows)
        except Exception as exc:
            log_event(
                "context_expansion_lookup_failed",
                component="retrieval.context_expansion",
                level=logging.WARNING,
                source_document_id=str(doc_id),
                error_type=type(exc).__name__,
            )
            rows_by_doc[doc_id] = ()

    # 3. Assemble deduplicated, bounded expanded evidence:
    #    Interleave cross-references first when explicitly referenced, plus siblings per article.
    expanded: list[UnifiedEvidence] = []
    total_chars = 0
    next_rank = len(primary) + 1

    def _try_add(row: dict[str, object], seed: UnifiedEvidence, reason: str, ref_label: str | None = None) -> bool:
        nonlocal total_chars, next_rank
        if len(expanded) >= config.max_total_expanded_chunks:
            return False
        content_len = len(str(row.get("content") or ""))
        if total_chars + content_len > config.max_expanded_chars and expanded:
            return False
        item = _build_expanded_evidence(
            row, seed, mode=response.mode, rank=next_rank, reason=reason, ref_label=ref_label
        )
        if item is None or item.retrieval_chunk_id in seen_ids:
            return False
        seen_ids.add(item.retrieval_chunk_id)
        expanded.append(item)
        total_chars += len(item.content)
        next_rank += 1
        return True

    # Add Cross-References first (high precision, small count per ref)
    for seed, ref in cross_ref_plans:
        if len(expanded) >= config.max_total_expanded_chunks:
            break
        candidates = rows_by_doc.get(seed.source_document_id, ())
        matched = select_cross_ref_rows(
            candidates,
            ref=ref,
            already_seen=seen_ids,
            max_count=config.max_cross_ref_chunks_per_ref,
        )
        ref_label = f"article-{ref.article}" + (f"-clause-{ref.clause}" if ref.clause else "") + (
            f"-point-{ref.point}" if ref.point else ""
        )
        for row in matched:
            _try_add(row, seed, "cross_reference", ref_label=ref_label)

    # Add Siblings (prioritizing sibling clauses/exceptions in same Article)
    for seed, prefix in sibling_plans:
        if len(expanded) >= config.max_total_expanded_chunks:
            break
        candidates = rows_by_doc.get(seed.source_document_id, ())
        siblings = select_sibling_rows(
            candidates,
            article_prefix=prefix,
            seed_node_id=seed.node_id,
            seed_chunk_id=seed.retrieval_chunk_id,
            already_seen=seen_ids,
            max_count=config.max_siblings_per_article,
        )
        for row in siblings:
            _try_add(row, seed, "sibling")

    return tuple(expanded)

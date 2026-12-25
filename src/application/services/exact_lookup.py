"""Resolve one exact citation against bounded, version-consistent source rows."""

import asyncio
import hashlib
import re
from collections import defaultdict
from datetime import date

from src.applications.tillegal.agents.query.exact import normalized
from src.applications.tillegal.ingestion.crawler.parsers.legal_markdown import _table_chunks
from src.integrations.database.repositories.parsed_document_repository import DocumentBlockWrite


class ExactLookupError(ValueError):
    pass


def select_source(sources, target, request):
    matched = [
        s
        for s in sources
        if normalized(s["document_number"]) == normalized(target.number)
        and normalized(s["document_type"]) == target.document_type
        and (not target.authority or normalized(s["issuing_authority"]) == target.authority)
    ]
    if not matched:
        raise ExactLookupError("EXACT_LOOKUP_SOURCE_UNRESOLVED")
    permitted = [s for s in matched if s["usage_policy"] in request.allowed_usage_policies]
    if not permitted:
        raise ExactLookupError("EXACT_LOOKUP_POLICY_EXCLUDED")
    current = []
    for s in permitted:
        start, end = (date.fromisoformat(str(s[k])) if s.get(k) else None for k in ("effective_from", "effective_to"))
        if start and end and start > end:
            raise ExactLookupError("EXACT_LOOKUP_VERSION_UNRESOLVED")
        if (start is None or start <= request.as_of_date) and (end is None or request.as_of_date < end):
            current.append(s)
    if not current:
        raise ExactLookupError("EXACT_LOOKUP_TEMPORAL_EXCLUDED")
    if len(current) != 1:
        group = current[0].get("canonical_document_id")
        if not group or any(s.get("canonical_document_id") != group for s in current):
            raise ExactLookupError("EXACT_LOOKUP_SOURCE_AMBIGUOUS")
        return min(current, key=lambda s: str(s["id"]))
    return current[0]


def _ancestor_chain(node_id, nodes):
    result = []
    seen = set()
    while node_id is not None:
        if node_id in seen or node_id not in nodes:
            raise ExactLookupError("EXACT_LOOKUP_STRUCTURE_UNRESOLVED")
        seen.add(node_id)
        node = nodes[node_id]
        result.append(node)
        node_id = node["parent_node_id"]
    return result


def _locator(chain):
    result = {}
    for node in reversed(chain):
        kind = node["kind"]
        prefix = {"article": "điều", "clause": "khoản", "point": "điểm"}.get(kind)
        if prefix:
            match = re.match(prefix + r"\s+(\d+[a-zđ]?|[a-zđ])\b", normalized(node["label"]))
            if not match or kind in result:
                raise ExactLookupError("EXACT_LOOKUP_LOCATOR_UNRESOLVED")
            result[kind] = match[1]
    return result


def _table_rows(block, breadcrumb):
    """Reuse parser rendering with the token budget disabled to recover complete rows."""
    parsed = DocumentBlockWrite.model_validate(
        {
            key: block[key]
            for key in ("block_id", "node_id", "block_type", "content", "ordinal", "start_offset", "end_offset")
        }
    )
    return _table_chunks(parsed, breadcrumb + " > ", breadcrumb, lambda _: 0, 1, 0)


def _bind_chunk(chunk, chain, nodes, blocks_by_id, all_blocks, source, structure_id):
    """Check the exact parser representation before adding any source coverage."""
    if str(chunk.get("source_document_id")) != str(source["id"]) or str(chunk.get("document_structure_id")) != str(
        structure_id
    ):
        raise ExactLookupError("EXACT_LOOKUP_BLOCK_OWNERSHIP_MISMATCH")
    if hashlib.sha256(chunk["content"].encode("utf-8")).hexdigest() != chunk.get("content_sha256"):
        raise ExactLookupError("CONTENT_HASH_MISMATCH")
    meta = chunk["metadata"]
    spans = meta.get("block_spans")
    if not isinstance(spans, list) or not spans:
        raise ExactLookupError("EXACT_LOOKUP_INCOMPLETE_EVIDENCE")
    breadcrumb = " > ".join(
        [source["title"], *(n["label"] for n in reversed(chain) if n["kind"] != "document" and n["label"])]
    )
    if meta.get("breadcrumb") != breadcrumb:
        raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_MISMATCH")

    bound = []
    for span in spans:
        if not isinstance(span, dict) or set(span) != {"block_id", "content_start", "content_end"}:
            raise ExactLookupError("EXACT_LOOKUP_INVALID_SPAN")
        bid, start, end = (span[k] for k in ("block_id", "content_start", "content_end"))
        if not isinstance(bid, str):
            raise ExactLookupError("EXACT_LOOKUP_INVALID_SPAN")
        block = blocks_by_id.get(bid)
        if block is None or block["block_type"] == "heading":
            raise ExactLookupError("EXACT_LOOKUP_BLOCK_OWNERSHIP_MISMATCH")
        # A merged clause group is anchored at the clause node while its spans
        # also cover the direct point blocks beneath that clause.
        if block["node_id"] != chunk["node_id"]:
            node = nodes.get(block["node_id"])
            if node is None or node["parent_node_id"] != chunk["node_id"] or node["kind"] != "point":
                raise ExactLookupError("EXACT_LOOKUP_BLOCK_OWNERSHIP_MISMATCH")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(block["content"]):
            raise ExactLookupError("EXACT_LOOKUP_INVALID_SPAN")
        bound.append((block, start, end))

    first, last = bound[0][0], bound[-1][0]
    ids = [block["block_id"] for block, _, _ in bound]
    if (
        len(set(ids)) != len(ids)
        or meta.get("block_ids") != ids
        or chunk.get("block_id") != ids[0]
        or chunk.get("start_offset") != first["start_offset"]
        or chunk.get("end_offset") != last["end_offset"]
    ):
        raise ExactLookupError("EXACT_LOOKUP_INVALID_SPAN")

    if first["block_type"] == "table":
        # A split table piece repeats the row span. That span alone cannot prove full row coverage.
        if len(bound) != 1 or chunk["chunk_type"] != "table":
            raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_UNVERIFIED")
        for rendered in _table_rows(first, breadcrumb):
            if rendered.metadata == meta and rendered.content == chunk["content"]:
                return [(ids[0], bound[0][1], bound[0][2])]
        raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_UNVERIFIED")

    if any(block["block_type"] == "table" for block, _, _ in bound):
        raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_UNVERIFIED")
    if chunk["chunk_type"] != (first["block_type"] if len(bound) == 1 else "text"):
        raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_MISMATCH")
    for i, (block, start, end) in enumerate(bound):
        if (i > 0 and (start != 0 or block["ordinal"] != bound[i - 1][0]["ordinal"] + 1)) or (
            i < len(bound) - 1 and end != len(block["content"])
        ):
            raise ExactLookupError("EXACT_LOOKUP_INVALID_SPAN")
    context = meta.get("context_block_ids")
    prefix = breadcrumb + " > "
    if context:
        if not isinstance(context, list) or len(context) != 1 or chain[0]["kind"] not in {"point", "clause"}:
            raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_MISMATCH")
        # Parser selects the last non-heading parent block before the first block of this group.
        group_start = first["ordinal"]
        by_ordinal = {b["ordinal"]: b for b in all_blocks}
        while (previous := by_ordinal.get(group_start - 1)) and (
            previous["node_id"] == first["node_id"]
            and previous["block_type"] not in {"heading", "table"}
            and previous["content"].strip()
        ):
            group_start -= 1
        lead = max(
            (
                b
                for b in all_blocks
                if b["ordinal"] < group_start
                and b["node_id"] == chain[0]["parent_node_id"]
                and b["block_type"] != "heading"
            ),
            key=lambda b: b["ordinal"],
            default=None,
        )
        if lead is None or context != [lead["block_id"]] or not lead["content"].rstrip().endswith(":"):
            raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_MISMATCH")
        prefix += lead["content"] + "\n\n"
    elif context != []:
        raise ExactLookupError("EXACT_LOOKUP_REPRESENTATION_UNVERIFIED")
    text = "\n\n".join(block["content"][start:end] for block, start, end in bound)
    if prefix + text != chunk["content"]:
        raise ExactLookupError("EXACT_LOOKUP_BLOCK_CONTENT_MISMATCH")
    return [(block["block_id"], start, end) for block, start, end in bound]


def select_provision(nodes, blocks, chunks, target, budget, *, source=None, structure_id=None):
    if source is None or structure_id is None:
        raise ExactLookupError("EXACT_LOOKUP_BLOCK_OWNERSHIP_UNVERIFIED")
    by_id = {n["node_id"]: n for n in nodes}
    if len(by_id) != len(nodes) or len({b["block_id"] for b in blocks}) != len(blocks):
        raise ExactLookupError("EXACT_LOOKUP_STRUCTURE_UNRESOLVED")
    chains = {node_id: _ancestor_chain(node_id, by_id) for node_id in by_id}
    required = {k: getattr(target, k) for k in ("article", "clause", "point") if getattr(target, k)}
    target_kind = next(reversed(required))
    roots = [
        node
        for node in nodes
        if node["kind"] == target_kind
        and all(_locator(chains[node["node_id"]]).get(k) == value for k, value in required.items())
    ]
    if len(roots) != 1:
        raise ExactLookupError("EXACT_LOOKUP_LOCATOR_UNRESOLVED")
    root = roots[0]["node_id"]
    descendants = {key for key, chain in chains.items() if any(n["node_id"] == root for n in chain)}
    root_ancestors = {n["node_id"] for n in chains[root]}
    blocks_by_id = {b["block_id"]: b for b in blocks}
    texts = {
        b["block_id"]: b
        for b in blocks
        if b["block_type"] != "heading" and b["node_id"] in descendants and b["content"].strip()
    }
    coverage = defaultdict(list)
    selected = []
    for chunk in sorted(chunks, key=lambda c: (c["ordinal"], str(c["id"]))):
        anchor = chunk["node_id"]
        if anchor not in descendants and anchor not in root_ancestors:
            spans = chunk["metadata"].get("block_spans") or []
            if chunk.get("block_id") in texts or any(
                isinstance(s, dict) and isinstance(s.get("block_id"), str) and s["block_id"] in texts for s in spans
            ):
                raise ExactLookupError("EXACT_LOOKUP_BLOCK_OWNERSHIP_MISMATCH")
            continue
        if anchor not in descendants:
            # A merged clause group anchored above the target point carries
            # provision evidence only when one of its spans covers a target block.
            spans = chunk["metadata"].get("block_spans") or []
            if not any(
                isinstance(s, dict) and isinstance(s.get("block_id"), str) and s["block_id"] in texts for s in spans
            ):
                continue
        for bid, start, end in _bind_chunk(
            chunk, chains[anchor], by_id, blocks_by_id, blocks, source, structure_id
        ):
            coverage[bid].append((start, end))
        selected.append(chunk)
    if not selected:
        raise ExactLookupError("EXACT_LOOKUP_CHUNKS_UNRESOLVED")
    for bid, block in texts.items():
        text = block["content"]
        spans = coverage[bid]
        if block["block_type"] == "table":
            chain = chains[block["node_id"]]
            breadcrumb = " > ".join(
                [source["title"], *(n["label"] for n in reversed(chain) if n["kind"] != "document" and n["label"])]
            )
            expected = {
                (s["content_start"], s["content_end"])
                for row in _table_rows(block, breadcrumb)
                for s in row.metadata["block_spans"]
            }
            if not expected or set(spans) != expected:
                raise ExactLookupError("EXACT_LOOKUP_INCOMPLETE_EVIDENCE")
            continue
        pos = 0
        for start, end in sorted(spans):
            if start > pos and text[pos:start].strip():
                raise ExactLookupError("EXACT_LOOKUP_INCOMPLETE_EVIDENCE")
            pos = max(pos, end)
        if text[pos:].strip():
            raise ExactLookupError("EXACT_LOOKUP_INCOMPLETE_EVIDENCE")
    if len(selected) > budget:
        raise ExactLookupError("EXACT_LOOKUP_EVIDENCE_BUDGET")
    binding = dict(
        source_document_id=source["id"],
        document_structure_id=structure_id,
        document_number=source["document_number"],
        document_type=source["document_type"],
        authority=source["issuing_authority"],
        provision_node_id=root,
        **required,
    )
    return selected, binding


class ExactLookup:
    def __init__(self, repository):
        self.repository = repository

    async def resolve(self, target, request):
        return await asyncio.to_thread(self.repository.resolve, target, request)

"""Deterministic, bound accumulated context selection. No model, reader or network I/O."""

import json
from copy import deepcopy
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .adapter import bind_native, restore_carrier
from .binding import digest
from .context import check
from .contracts import ContextBlock, VerifyError


class ExpansionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_context_chars: int = Field(default=12000, ge=128, le=12000, strict=True)
    max_candidates_per_citation: int = Field(default=128, ge=1, le=256, strict=True)
    max_expansions_per_citation: int = Field(default=2, ge=0, le=4, strict=True)
    max_semantic_calls: int = Field(default=10, ge=1, le=10, strict=True)
    max_claims: int = Field(default=10, ge=1, le=64, strict=True)
    max_citations: int = Field(default=4, ge=1, le=4, strict=True)
    max_pack_bytes: int = Field(default=2000000, ge=1024, le=4000000, strict=True)


class ContextCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    claim_id: str
    original_citation_id: str
    cited_evidence_id: str
    evidence_id: str
    classification: Literal["ELIGIBLE_EXPANSION", "ALTERNATIVE_SOURCE", "UNKNOWN_RELATION"]
    reason: str
    source_identity: dict
    content_sha256: str
    provenance: list[dict]
    context: ContextBlock | None = None
    omitted_reason: str | None = None


class ContextPack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schema_version: Literal["verify-context-v1"] = "verify-context-v1"
    base_binding: dict
    config: ExpansionConfig
    cited_contexts: tuple[ContextBlock, ...]
    candidates: tuple[ContextCandidate, ...]
    diagnostics: tuple[dict, ...]


def relation(original, candidate):
    if original["source_document_id"] != candidate["source_document_id"]:
        return "ALTERNATIVE_SOURCE", "DIFFERENT_DOCUMENT"
    for key in ("source_snapshot_id", "document_structure_id"):
        if not original.get(key) or not candidate.get(key):
            return "UNKNOWN_RELATION", key.upper() + "_UNKNOWN"
        if original[key] != candidate[key]:
            return "UNKNOWN_RELATION", key.upper() + "_MISMATCH"
    for item in (original, candidate):
        snapshot = item.get("source_metadata", {}).get("source_snapshot_id")
        if snapshot is not None and snapshot != item["source_snapshot_id"]:
            return "UNKNOWN_RELATION", "SNAPSHOT_METADATA_CONFLICT"
    for key in ("document_version_id", "component_id"):
        left = original.get(key) or original.get("source_metadata", {}).get(key)
        right = candidate.get(key) or candidate.get("source_metadata", {}).get(key)
        if left != right:
            return "UNKNOWN_RELATION", key.upper() + "_MISMATCH_OR_UNKNOWN"
    for key in ("issued_on", "effective_from", "effective_to", "effect_status_reported"):
        if original.get(key) != candidate.get(key):
            return "UNKNOWN_RELATION", "VERSION_METADATA_CONFLICT"
    if original.get("node_id") and original["node_id"] == candidate.get("node_id"):
        return "ELIGIBLE_EXPANSION", "SAME_STORED_NODE"
    if original.get("block_id") and original["block_id"] == candidate.get("block_id"):
        if original.get("node_id") and candidate.get("node_id") and original["node_id"] != candidate["node_id"]:
            return "UNKNOWN_RELATION", "BLOCK_NODE_CONFLICT"
        return "ELIGIBLE_EXPANSION", "SAME_STORED_BLOCK"

    def labels(item, key):
        value = item.get("chunk_metadata", {}).get(key, [])
        return {x for x in value if isinstance(x, str) and x} if isinstance(value, list) else set()

    old_blocks = labels(original, "block_ids") | ({original["block_id"]} if original.get("block_id") else set())
    new_blocks = labels(candidate, "block_ids") | ({candidate["block_id"]} if candidate.get("block_id") else set())
    if old_blocks & labels(candidate, "context_block_ids") or new_blocks & labels(original, "context_block_ids"):
        return "ELIGIBLE_EXPANSION", "EXPLICIT_CONTEXT_BLOCK_LINK"
    return "UNKNOWN_RELATION", "STRUCTURAL_RELATION_UNPROVEN"


def block(claim_id, rid, eid, native, text, origin):
    cut = len(text) < len(native["content"])
    observed_gap = cut or text.rstrip().endswith(("...", "…")) or "[phần ngoại lệ bị thiếu]" in text
    return ContextBlock(
        claim_id=claim_id,
        context_id=f"{claim_id}:{rid}:{origin}:{eid}",
        evidence_id=eid,
        original_citation_ids=(rid,),
        source_document_id=native["source_document_id"],
        structure_id=native.get("document_structure_id"),
        node_id=native.get("node_id"),
        block_id=native.get("block_id"),
        chunk_id=native["retrieval_chunk_id"],
        text=text,
        sha256=sha256(text.encode("utf-8")).hexdigest(),
        origin=origin,
        representation=native["content_representation"],
        snapshot_id=native.get("source_snapshot_id"),
        completeness=check("FAIL", "OBSERVED_TEXTUAL_GAP")
        if observed_gap
        else check("UNKNOWN", "LEGAL_CONTEXT_CLOSURE_UNPROVEN"),
        truncated=cut,
        source_metadata_json=json.dumps(native["source_metadata"], ensure_ascii=False, sort_keys=True),
        chunk_metadata_json=json.dumps(native["chunk_metadata"], ensure_ascii=False, sort_keys=True),
    )


def build_context_pack(summary, carrier, *, config=None):
    config = ExpansionConfig.model_validate(config if config is not None else {})
    restored = restore_carrier(carrier)
    bound = bind_native(summary, restored)
    summary = bound.summary()
    evidence = restored.adapted.evidence_map
    refs = {r["citation_id"]: r for r in summary["citations"]}
    cited, candidates, diagnostics = [], [], []
    claims = summary["claims"][: config.max_claims]
    if len(claims) != len(summary["claims"]):
        diagnostics.append({"reason": "CLAIM_SCAN_CAP", "omitted_count": len(summary["claims"]) - len(claims)})
    for claim in claims:
        selected = claim["citation_ids"][: config.max_citations]
        if len(selected) != len(claim["citation_ids"]):
            diagnostics.append({"claim_id": claim["claim_id"], "reason": "CITATION_SCAN_CAP"})
        remaining = config.max_context_chars
        # Reserve capacity for every cited passage before considering any expansion.
        for rid in selected:
            eid = refs[rid]["evidence_id"]
            native = evidence[eid]["native"]
            if remaining <= 0:
                diagnostics.append(
                    {"claim_id": claim["claim_id"], "citation_id": rid, "reason": "CITED_CONTEXT_OMITTED"}
                )
                continue
            text = native["content"][:remaining]
            remaining -= len(text)
            cited.append(block(claim["claim_id"], rid, eid, native, text, "cited"))
        already_cited = {refs[r]["evidence_id"] for r in claim["citation_ids"]}
        for rid in selected:
            eid = refs[rid]["evidence_id"]
            original = evidence[eid]["native"]
            potential = [e for e in sorted(evidence) if e not in already_cited]
            if len(potential) > config.max_candidates_per_citation:
                diagnostics.append(
                    {
                        "claim_id": claim["claim_id"],
                        "citation_id": rid,
                        "reason": "CANDIDATE_SCAN_CAP",
                        "omitted_count": len(potential) - config.max_candidates_per_citation,
                    }
                )
            count, seen = 0, set()
            for extra_id in potential[: config.max_candidates_per_citation]:
                entry = evidence[extra_id]
                native = entry["native"]
                classification, reason = relation(original, native)
                context, omitted = None, None
                if classification == "ELIGIBLE_EXPANSION":
                    identity = tuple(
                        native.get(k)
                        for k in (
                            "source_document_id",
                            "source_snapshot_id",
                            "document_structure_id",
                            "node_id",
                            "block_id",
                            "content_sha256",
                            "retrieval_chunk_id",
                            "content_representation",
                        )
                    )
                    identity += (
                        json.dumps(native["source_metadata"], sort_keys=True),
                        json.dumps(native["chunk_metadata"], sort_keys=True),
                    )
                    if identity in seen:
                        omitted = "DUPLICATE_CONTEXT_PAYLOAD"
                    elif count >= config.max_expansions_per_citation:
                        omitted = "EXPANSION_ITEM_CAP"
                    elif remaining <= 0:
                        omitted = "CONTEXT_CHAR_CAP"
                    else:
                        text = native["content"][:remaining]
                        remaining -= len(text)
                        context = block(claim["claim_id"], rid, extra_id, native, text, "expanded")
                        count += 1
                        seen.add(identity)
                candidates.append(
                    ContextCandidate(
                        claim_id=claim["claim_id"],
                        original_citation_id=rid,
                        cited_evidence_id=eid,
                        evidence_id=extra_id,
                        classification=classification,
                        reason=reason,
                        source_identity={
                            k: native.get(k)
                            for k in (
                                "source_document_id",
                                "source_snapshot_id",
                                "document_structure_id",
                                "node_id",
                                "block_id",
                                "document_version_id",
                            )
                        },
                        content_sha256=native["content_sha256"],
                        provenance=deepcopy(entry.get("occurrences", [])),
                        context=context,
                        omitted_reason=omitted,
                    )
                )
    pack = ContextPack(
        base_binding=bound.binding(),
        config=config,
        cited_contexts=tuple(cited),
        candidates=tuple(candidates),
        diagnostics=tuple(diagnostics),
    )
    if len(pack.model_dump_json().encode("utf-8")) > config.max_pack_bytes:
        raise VerifyError("VERIFY_CONTEXT_PACK_SIZE_LIMIT")
    return pack


def validate_context_pack(summary, carrier, value):
    parsed = ContextPack.model_validate_json(json.dumps(value)) if isinstance(value, dict) else value
    if not isinstance(parsed, ContextPack):
        raise VerifyError("VERIFY_CONTEXT_PACK_TYPE")
    rebuilt = build_context_pack(summary, carrier, config=parsed.config)
    if rebuilt.model_dump(mode="json") != parsed.model_dump(mode="json"):
        raise VerifyError("VERIFY_CONTEXT_PACK_MISMATCH")
    return rebuilt


def context_binding(pack):
    return {
        **pack.base_binding,
        "policy_id": "tillegal-verify-expanded",
        "policy_version": "1",
        "context_schema_version": pack.schema_version,
        "context_pack_sha256": digest(
            {"schema_version": "verify-context-pack-v1", "pack": pack.model_dump(mode="json")}, "context"
        ),
    }


def claim_contexts(pack, claim_id):
    cited = [c for c in pack.cited_contexts if c.claim_id == claim_id]
    expanded = [x.context for x in pack.candidates if x.claim_id == claim_id and x.context is not None]
    return tuple([*cited, *expanded])


def selection_complete(pack, claim_id):
    contexts = claim_contexts(pack, claim_id)
    return (
        not any(c.truncated for c in contexts)
        and not any(d.get("claim_id") in {None, claim_id} for d in pack.diagnostics)
        and not any(
            x.omitted_reason not in {None, "DUPLICATE_CONTEXT_PAYLOAD"}
            for x in pack.candidates
            if x.claim_id == claim_id and x.classification == "ELIGIBLE_EXPANSION"
        )
    )

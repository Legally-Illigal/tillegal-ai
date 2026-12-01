"""Mandatory native context projection plus optional bounded exact-source read adapter."""

import json
from hashlib import sha256
from typing import Protocol

from .contracts import DIMENSIONS, Check, ContextBlock, VerifyError, VerifyLimits


class CitationReader(Protocol):
    def resolve(self, citations: list[dict]) -> dict[str, dict]: ...


def check(outcome="UNKNOWN", *reasons, proof_ids=()) -> Check:
    return Check(outcome=outcome, reason_codes=tuple(reasons), proof_ids=tuple(proof_ids))


def initial_dimensions(claim: dict) -> dict[str, Check]:
    dimensions = {k: check("UNKNOWN", "NOT_INDEPENDENTLY_ESTABLISHED") for k in DIMENSIONS}
    dimensions["payload_integrity"] = check("PASS", "NATIVE_BINDING_VALIDATED")
    dimensions["source_identity"] = check("PASS", "NATIVE_RECORD_IDENTITY_ONLY")
    dimensions["execution"] = check("NOT_EVALUATED", "SEMANTIC_NOT_RUN")
    dimensions["applicability"] = (
        check("NOT_APPLICABLE", "SOURCE_STATEMENT")
        if claim.get("statement_type") == "source_statement"
        else check("UNKNOWN", "USER_FACTS_NOT_INDEPENDENTLY_VERIFIED")
    )
    dimensions["source_authority"] = check("UNKNOWN", "AUTHENTICITY_NOT_PROVEN_BY_URL_OR_UUID")
    dimensions["temporal_validity"] = check("UNKNOWN", "TEMPORAL_METADATA_NOT_COMPLETE_PROOF")
    dimensions["legal_version"] = check("UNKNOWN", "LEGAL_VERSION_LINEAGE_UNAVAILABLE")
    return dimensions


class ContextBuilder:
    def __init__(self, reader: CitationReader | None = None, limits: VerifyLimits | None = None):
        self.reader = reader
        self.limits = limits or VerifyLimits()

    def build_accumulated(self, claim, context_pack):
        """Pure projection of a pack already validated by the Verify intake."""
        from .context_pack import claim_contexts

        return claim_contexts(context_pack, claim["claim_id"])

    def build(self, claim: dict, citations: list[dict]) -> tuple[tuple[ContextBlock, ...], dict[str, dict], list[dict]]:
        contexts, pairs, errors = [], {}, []
        # Claims may reference more citations than the verify budget allows; mirror the
        # context-pack scan cap instead of failing the whole claim deterministically.
        if len(citations) > self.limits.max_citations:
            errors.append({"code": "VERIFY_CITATION_SCAN_CAP", "stage": "context"})
            citations = citations[: self.limits.max_citations]
        resolved = {}
        if self.reader:
            try:
                resolved = self.reader.resolve(citations)
            except (VerifyError, TimeoutError) as exc:
                errors.append({"code": getattr(exc, "code", "VERIFY_DATABASE_TIMEOUT"), "stage": "context"})
        remaining = self.limits.max_context_chars
        for citation in citations:
            rid = citation["citation_id"]
            dims = initial_dimensions(claim)
            row = resolved.get(rid, {})
            if row.get("state") == "WRONG_SOURCE":
                dims["source_identity"] = check("FAIL", "CONFIRMED_WRONG_STORED_SOURCE")
            elif row.get("state") == "SNAPSHOT_CHANGED":
                errors.append({"code": "VERIFY_SNAPSHOT_CHANGED", "stage": "context", "citation_id": rid})
            elif row.get("state") == "MISSING":
                dims["source_identity"] = check("UNKNOWN", "STORED_RECORD_MISSING_CACHED_EVIDENCE_READABLE")
            elif row.get("state") == "FOUND":
                dims["source_identity"] = check("PASS", "STORED_SOURCE_MATCH", proof_ids=(str(row["source"]["id"]),))
                dims["citation_location"] = check("UNKNOWN", "PARSER_LOCATION_ONLY_NOT_CANONICAL_LEGAL_PROOF")
            bound_chunk = row.get("chunk") if row.get("state") == "FOUND" else None
            native_snapshot = citation["source_metadata"].get("source_snapshot_id")
            stored_snapshot = (row.get("source") or {}).get("source_snapshot_id")
            if (
                native_snapshot is not None
                and stored_snapshot is not None
                and str(native_snapshot) != str(stored_snapshot)
            ):
                errors.append({"code": "VERIFY_SNAPSHOT_CHANGED", "stage": "context", "citation_id": rid})
                row = {}  # Do not mix the old native context with another stored source snapshot.
                bound_chunk = None
            texts = [(citation["content"], "cited", "retrieval_chunk_content", None, False)]
            # Prioritize the cited text; expansion never replaces it or silently uses alternatives.
            texts += [
                (b["content"], "expanded", "parsed_block", b["block_id"], b.get("truncated", False))
                for b in row.get("blocks", [])
            ]
            for i, (text, origin, representation, block_id, truncated) in enumerate(texts):
                if remaining <= 0:
                    dims["evidence_completeness"] = check("FAIL", "CONTEXT_CHAR_CAP_OMITTED_TEXT")
                    break
                cut = truncated or len(text) > remaining
                text = text[:remaining]
                remaining -= len(text)
                gap = (
                    cut
                    or bool(row.get("node_cap_hit") or row.get("block_cap_hit"))
                    or text.rstrip().endswith(("...", "…"))
                    or "[phần ngoại lệ bị thiếu]" in text
                )
                completeness = (
                    check("FAIL", "OBSERVED_TEXTUAL_GAP") if gap else check("UNKNOWN", "LEGAL_CONTEXT_CLOSURE_UNPROVEN")
                )
                if gap:
                    dims["evidence_completeness"] = completeness
                contexts.append(
                    ContextBlock(
                        claim_id=claim["claim_id"],
                        context_id=f"{rid}:{origin}:{i}",
                        evidence_id=citation["evidence_id"],
                        original_citation_ids=(rid,),
                        source_document_id=citation["document_id"],
                        structure_id=str(bound_chunk["document_structure_id"]) if bound_chunk else None,
                        node_id=bound_chunk.get("node_id") if bound_chunk else None,
                        block_id=block_id,
                        chunk_id=citation["chunk_id"],
                        text=text,
                        sha256=sha256(text.encode("utf-8")).hexdigest(),
                        origin=origin,
                        representation=representation,
                        completeness=completeness,
                        truncated=cut,
                        source_metadata_json=json.dumps(
                            citation["source_metadata"], ensure_ascii=False, sort_keys=True
                        ),
                        chunk_metadata_json=json.dumps(citation["chunk_metadata"], ensure_ascii=False, sort_keys=True),
                        snapshot_id=str(native_snapshot)
                        if native_snapshot is not None and str(native_snapshot) == str(stored_snapshot)
                        else None,
                    )
                )
            pairs[rid] = {
                "original_citation": citation,
                "dimensions": dims,
                "semantic": None,
                "attribution_quality": "UNKNOWN",
                "verification_status": None,
            }
        return tuple(contexts), pairs, errors

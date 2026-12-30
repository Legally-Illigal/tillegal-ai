"""Cross-field report validation against the exact bound Summary and deterministic policy."""

import json
from hashlib import sha256

from .context import initial_dimensions
from .contracts import DIMENSIONS, Check, SemanticAssessment
from .decision import aggregate, combine_dimensions, content_supported, decide
from .semantic import WireQuote, resolve_quote

CITATION_FIELDS = {
    "citation_id",
    "evidence_id",
    "document_id",
    "chunk_id",
    "document_version_id",
    "content_sha256",
    "title",
    "source_url",
}


def require(condition, code):
    if not condition:
        raise ValueError(code)


def assessment(value, contexts, rid=None):
    if value is None:
        return None
    parsed = SemanticAssessment.model_validate_json(json.dumps(value))
    require(bool(parsed.quotes), "VERIFY_REPORT_QUOTES_MISSING")
    for quote in parsed.quotes:
        resolved = resolve_quote(
            WireQuote(context_id=quote.context_id, evidence_id=quote.evidence_id, quote=quote.quote), contexts, rid
        )
        require(resolved.resolution == "RESOLVED" and resolved == quote, "VERIFY_REPORT_QUOTE_MISMATCH")
    return parsed


def validate_report_content(summary, report):
    """Validate structure/policy, not re-evaluate legal meaning or authenticate external proofs."""
    if report.run_status == "SKIPPED":
        require(summary["status"] == "ABSTAINED_UNVERIFIED" and not summary["claims"], "VERIFY_REPORT_INVALID_SKIP")
        require(
            not report.claim_reports
            and not report.context_manifest
            and not report.errors
            and report.overall_status is None,
            "VERIFY_REPORT_INVALID_SKIP",
        )
        return
    if report.run_status == "ERROR":
        require(
            bool(report.errors)
            and not report.claim_reports
            and not report.context_manifest
            and report.overall_status is None,
            "VERIFY_REPORT_INVALID_ERROR",
        )
        return
    require(summary["status"] == "DRAFT_UNVERIFIED", "VERIFY_REPORT_UPSTREAM_STATUS")
    require(
        [r.claim_id for r in report.claim_reports] == [c["claim_id"] for c in summary["claims"]],
        "VERIFY_REPORT_CLAIMS_MISMATCH",
    )
    claims = {c["claim_id"]: c for c in summary["claims"]}
    citations = {c["citation_id"]: c for c in summary["citations"]}
    for context in report.context_manifest:
        require(context.claim_id in claims, "VERIFY_REPORT_CONTEXT_CLAIM_MISMATCH")
        require(
            bool(context.original_citation_ids)
            and set(context.original_citation_ids) <= set(claims[context.claim_id]["citation_ids"]),
            "VERIFY_REPORT_CONTEXT_CITATION_MISMATCH",
        )
        require(
            context.sha256 == sha256(context.text.encode("utf-8")).hexdigest(), "VERIFY_REPORT_CONTEXT_HASH_MISMATCH"
        )
        for rid in context.original_citation_ids:
            citation = citations[rid]
            require(
                (context.evidence_id, context.source_document_id, context.chunk_id)
                == (citation["evidence_id"], citation["document_id"], citation["chunk_id"]),
                "VERIFY_REPORT_CONTEXT_SOURCE_MISMATCH",
            )
            if context.origin == "cited":
                require(citation["content"].startswith(context.text), "VERIFY_REPORT_CITED_CONTENT_MISMATCH")
    flattened_errors = []
    for claim_report in report.claim_reports:
        original = claims[claim_report.claim_id]
        require(
            claim_report.original_text == original["text"]
            and list(claim_report.original_citation_ids) == original["citation_ids"],
            "VERIFY_REPORT_ORIGINAL_CLAIM_MISMATCH",
        )
        # The context scan cap bounds a claim's evaluated citations to a prefix of
        # citation_ids (VERIFY_CITATION_SCAN_CAP); pairs cover exactly that subset.
        require(
            claim_report.pairs
            and list(claim_report.pairs) == list(original["citation_ids"][: len(claim_report.pairs)]),
            "VERIFY_REPORT_PAIR_COVERAGE",
        )
        contexts = tuple(c for c in report.context_manifest if c.claim_id == claim_report.claim_id)
        technical = bool(claim_report.errors)
        pairs = {}
        supported_seen = False
        for rid in claim_report.pairs:
            pair = claim_report.pairs[rid]
            require(
                set(pair)
                == {"original_citation", "dimensions", "semantic", "attribution_quality", "verification_status"},
                "VERIFY_REPORT_PAIR_SHAPE",
            )
            require(
                pair["original_citation"] == {k: v for k, v in citations[rid].items() if k in CITATION_FIELDS},
                "VERIFY_REPORT_ORIGINAL_CITATION_MISMATCH",
            )
            require(set(pair["dimensions"]) == set(DIMENSIONS), "VERIFY_REPORT_DIMENSIONS_MISMATCH")
            dimensions = {k: Check.model_validate_json(json.dumps(v)) for k, v in pair["dimensions"].items()}
            initial = initial_dimensions(original)
            # Policy v1 has no authority/version/temporal proof resolver. A report
            # cannot upgrade these gates just by editing its own outcome/proof IDs.
            for key in ("payload_integrity", "source_authority", "legal_version", "temporal_validity", "applicability"):
                require(dimensions[key] == initial[key], "VERIFY_REPORT_UNPROVEN_GATE_UPGRADE")
            semantic = assessment(pair["semantic"], contexts, rid)
            quality = "UNKNOWN"
            if semantic is not None:
                if semantic.label == "SUPPORTED":
                    quality = "REDUNDANT" if supported_seen else "SUPPORTING"
                    supported_seen = True
                elif semantic.label == "PARTIALLY_SUPPORTED":
                    quality = "COMPLEMENTARY"
                elif semantic.label == "NOT_SUPPORTED":
                    quality = "UNRELATED"
            require(pair["attribution_quality"] == quality, "VERIFY_REPORT_ATTRIBUTION_MISMATCH")
            require(
                dimensions["execution"].outcome == ("ERROR" if technical else "PASS"),
                "VERIFY_REPORT_EXECUTION_MISMATCH",
            )
            require(
                pair["verification_status"] == decide(dimensions, semantic, execution_error=technical),
                "VERIFY_REPORT_PAIR_STATUS_MISMATCH",
            )
            pairs[rid] = {**pair, "dimensions": dimensions, "semantic": semantic}
        if len(original["citation_ids"]) == 1:
            rid = original["citation_ids"][0]
            require(
                claim_report.joint is None and claim_report.joint_derived_from_citation_id == rid,
                "VERIFY_REPORT_JOINT_MISMATCH",
            )
            joint = pairs[rid]["semantic"]
        else:
            require(claim_report.joint_derived_from_citation_id is None, "VERIFY_REPORT_JOINT_MISMATCH")
            joint = assessment(claim_report.joint.model_dump(mode="json") if claim_report.joint else None, contexts)
        dimensions = combine_dimensions(pairs)
        require(claim_report.dimensions == dimensions, "VERIFY_REPORT_DIMENSIONS_MISMATCH")
        require(claim_report.content_supported == content_supported(joint), "VERIFY_REPORT_SUPPORT_MISMATCH")
        expected = decide(
            dimensions,
            joint,
            execution_error=technical,
            confirmed_invalid=any(p["verification_status"] == "INVALID" for p in pairs.values()),
            attribution_uncertain=any(p["attribution_quality"] in {"UNRELATED", "UNKNOWN"} for p in pairs.values()),
        )
        require(claim_report.verification_status == expected, "VERIFY_REPORT_CLAIM_STATUS_MISMATCH")
        flattened_errors.extend(claim_report.errors)
    require(tuple(flattened_errors) == report.errors, "VERIFY_REPORT_ERRORS_MISMATCH")
    require(report.run_status == ("PARTIAL" if report.errors else "COMPLETE"), "VERIFY_REPORT_RUN_STATUS_MISMATCH")
    require(
        report.overall_status == aggregate([c.verification_status for c in report.claim_reports]),
        "VERIFY_REPORT_OVERALL_STATUS_MISMATCH",
    )

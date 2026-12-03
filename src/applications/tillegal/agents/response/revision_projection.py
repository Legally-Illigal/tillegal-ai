"""Model-only Revision feedback; full reports remain code-owned and validated."""

from copy import deepcopy
from hashlib import sha256

from src.applications.tillegal.agents.judge.support import canonical_json
from src.applications.tillegal.agents.response.schemas import SummaryError


def digest(value):
    return sha256(canonical_json(value)).hexdigest()


def revision_feedback(previous, carrier, report, selected, targets):
    """Call only after full check_report/validate_input; never use as a report."""
    native = carrier["adapted"]["evidence_map"]
    evidence = {e["evidence_id"]: e for e in selected}
    contexts = {}
    text_pool = {}
    provenance = {}
    scopes = []
    assessments = {}
    seen_reports = set()
    selections = {}

    def context_projection(block):
        value = deepcopy(block)
        text = value.pop("text")
        if sha256(text.encode("utf-8")).hexdigest() != value["sha256"]:
            raise SummaryError("REVISION_CONTEXT_HASH_MISMATCH")
        # Keep all context-specific provenance/metadata, without repeating text.
        eid = value["evidence_id"]
        n = (native.get(eid) or {}).get("native", {})
        e = evidence.get(eid)
        same = (
            e is not None
            and value.get("document_version_id", e.get("document_version_id")) == e.get("document_version_id")
            and text == e["content"]
            and value.get("source_document_id") == n.get("source_document_id")
            and value.get("snapshot_id") == n.get("source_snapshot_id")
            and value["sha256"] == n.get("content_sha256")
            and value.get("chunk_id") == n.get("retrieval_chunk_id")
            and value.get("representation") == n.get("content_representation")
        )
        if same:
            # The validated evidence ID binds version, source, hash and provenance.
            value["text_ref"] = {"evidence_id": eid}
        else:
            # Do not pool text across different source/version/provenance records.
            identity = {k: v for k, v in value.items() if k not in ("claim_id", "context_id", "original_citation_ids")}
            key = digest(identity)
            text_pool[key] = text
            value["text_ref"] = {"legal_text_id": key}
        for field in ("source_metadata_json", "chunk_metadata_json"):
            if field in value:
                metadata = value.pop(field)
                ref = digest(metadata)
                provenance[ref] = metadata
                value[field + "_ref"] = ref
        key = digest(value)
        contexts[key] = value
        return key

    def claim_projection(claim):
        value = deepcopy(claim)
        # Original text already occurs in previous_draft.claims, bound by claim_id.
        value.pop("original_text", None)
        value.pop("execution", None)
        return value

    def visit(current, path):
        signature = digest(current)
        if signature in seen_reports:
            return
        seen_reports.add(signature)
        values = [claim_projection(c) for c in current.get("claim_reports", [])]
        if values:
            key = digest(values)
            assessments[key] = values
            scopes.append({"scope": path, "assessment_ref": key})
        for block in current.get("context_manifest", []):
            context_projection(block)
        pack = current.get("context_pack") or {}
        for block in pack.get("cited_contexts", []):
            context_projection(block)
        for candidate in pack.get("candidates", []):
            selection = {k: deepcopy(v) for k, v in candidate.items() if k != "context"}
            if candidate.get("context"):
                selection["context_ref"] = context_projection(candidate["context"])
            selections[digest(selection)] = selection
        for name in ("base_report", "cited_report"):
            if current.get(name):
                visit(current[name], path + "/" + name)

    visit(report, "effective_report")
    # Citation text is supplied exactly once through selected evidence; the full
    # source metadata and original report remain available in workflow artifacts.
    citations = [
        {k: deepcopy(v) for k, v in c.items() if k not in ("content", "source_metadata")} for c in previous["citations"]
    ]
    return {
        "schema_version": "summary-revision-feedback-v1",
        "binding": deepcopy(report["binding"]),
        "target_claim_ids": list(targets),
        "citation_mapping": citations,
        "run_status": report["run_status"],
        "overall_status": report["overall_status"],
        "whole_response_verified": report.get("whole_response_verified", False),
        "errors": deepcopy(report.get("errors", [])),
        "assessment_scopes": scopes,
        "assessments": assessments,
        "expanded_claim_reports": [claim_projection(c) for c in report.get("expanded_claim_reports", [])],
        "context_selection": selections,
        "coverage": deepcopy(report.get("coverage")),
        "unreviewed_text_paths": deepcopy(report.get("unreviewed_text_paths", [])),
        "temporal_assessments": deepcopy(report.get("temporal_assessments", [])),
        "contexts": contexts,
        "legal_texts": text_pool,
        "provenance_metadata": provenance,
        "context_selection_diagnostics": deepcopy((report.get("context_pack") or {}).get("diagnostics", [])),
    }

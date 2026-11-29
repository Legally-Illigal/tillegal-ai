"""Faith-Search proposal boundary inside Verify; never retrieves or applies a URL secretly."""

from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator


class ReplacementProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    status: Literal["CANDIDATE", "UNRESOLVED", "ERROR"]
    reason: str
    original_citation: dict
    candidate_evidence_id: str | None = None
    requires_verification: Literal[True] = True

    @model_validator(mode="after")
    def coherent(self):
        if (self.status == "CANDIDATE") != (self.candidate_evidence_id is not None):
            raise ValueError("SOURCE_PROPOSAL_SHAPE")
        return self


def find_replacement(claim, original_citation, failure_reason, context, history):
    """Inspect already-budgeted Search candidates. No I/O, no acceptance proofs.

    context: candidate carrier and original_snapshot (summary/carrier/report).
    Native source ID, snapshot and both
    structural locators must match; unknown identity/location remains unresolved.
    A matching candidate is still not accepted until a bound Verify pass succeeds.
    """
    original = deepcopy(original_citation)

    def result(status, reason, eid=None):
        return ReplacementProposal(status=status, reason=reason, original_citation=original, candidate_evidence_id=eid)

    if failure_reason != "CITATION_UNAVAILABLE" or original["citation_id"] not in claim["citation_ids"]:
        return result("ERROR", "INVALID_SOURCE_FAILURE_CONTEXT")
    from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier

    try:
        from .integration import check_report
        from .recovery_policy import propose_recovery

        previous = context["original_snapshot"]
        check_report(previous["summary"], previous["carrier"], previous["report"])
        if claim not in previous["summary"]["claims"] or original not in previous["summary"]["citations"]:
            raise ValueError("SOURCE_ORIGINAL_CHANGED")
        action = propose_recovery(previous["report"])
        if action.action != "REPAIR_SOURCE" or original["citation_id"] not in action.citation_ids:
            raise ValueError("SOURCE_FAILURE_NOT_BOUND")
        old = restore_judge_carrier(previous["carrier"])
        carrier = restore_judge_carrier(context["carrier"])
        for key in ("request_id", "question", "query_plan", "as_of_date"):
            if old.adapted.judge_input[key] != carrier.adapted.judge_input[key]:
                raise ValueError("SOURCE_CONTEXT_CHANGED")
        evidence_store = carrier.adapted.evidence_map
        native = old.adapted.evidence_map[original["evidence_id"]]["native"]
        if evidence_store[original["evidence_id"]]["native"] != native:
            raise ValueError("SOURCE_ORIGINAL_PAYLOAD_CHANGED")
    except (KeyError, TypeError, ValueError):
        return result("ERROR", "SOURCE_CARRIER_INVALID")
    keys = ("source_document_id", "source_snapshot_id", "node_id", "block_id")
    if any(native.get(k) is None for k in keys):
        return result("UNRESOLVED", "SOURCE_IDENTITY_LOCATION_UNKNOWN")
    for eid, entry in evidence_store.items():
        candidate = entry["native"]
        if eid == original["evidence_id"] or eid in history:
            continue
        if all(candidate.get(k) == native[k] for k in keys):
            return result("CANDIDATE", "SOURCE_CANDIDATE_REQUIRES_VERIFY", eid)
    return result("UNRESOLVED", "NO_MATCHING_SOURCE_CANDIDATE")


def accept_replacement(summary, carrier, report):
    from .integration import check_report

    check_report(summary, carrier, report)
    return bool(
        report["run_status"] == "COMPLETE"
        and report["claim_reports"]
        and all(c["verification_status"] == "VERIFIED" for c in report["claim_reports"])
    )

"""Unit tests for multi-citation joint-supported handling in propose_recovery()."""

from src.applications.tillegal.agents.verify.recovery_policy import propose_recovery


def _multi_citation_report(r1_label: str, r2_label: str, joint_label: str, *, r1_gaps=(), r2_gaps=(), joint_gaps=()):
    return {
        "schema_version": "verify-v1",
        "errors": [],
        "claim_reports": [
            {
                "claim_id": "C1",
                "original_citation_ids": ["R1", "R2"],
                "verification_status": "UNVERIFIED",
                "content_supported": joint_label == "SUPPORTED",
                "errors": [],
                "dimensions": {
                    "applicability": {"outcome": "NOT_APPLICABLE", "reason_codes": ()},
                },
                "pairs": {
                    "R1": {"semantic": {"label": r1_label, "missing_conditions": list(r1_gaps)}},
                    "R2": {"semantic": {"label": r2_label, "missing_conditions": list(r2_gaps)}},
                },
                "joint": {"label": joint_label, "missing_conditions": list(joint_gaps)},
            }
        ],
    }


def test_multicitation_joint_supported_does_not_trigger_revise_or_search():
    # Both pairs are PARTIALLY_SUPPORTED (even with per-pair missing_conditions),
    # but joint assessment is SUPPORTED -> must STOP without false REVISE_DRAFT / SEARCH_MORE.
    report = _multi_citation_report(
        "PARTIALLY_SUPPORTED",
        "PARTIALLY_SUPPORTED",
        "SUPPORTED",
        r1_gaps=["Chỉ hỗ trợ vế 1"],
        r2_gaps=["Chỉ hỗ trợ vế 2"],
    )
    action = propose_recovery(report)
    assert action.action == "STOP"
    assert action.reason == "NO_SUPPORTED_RECOVERY_ACTION"


def test_multicitation_joint_partial_with_gap_triggers_search_more():
    report = _multi_citation_report(
        "PARTIALLY_SUPPORTED",
        "PARTIALLY_SUPPORTED",
        "PARTIALLY_SUPPORTED",
        joint_gaps=["Thiếu ngoại lệ tại khoản 3"],
    )
    action = propose_recovery(report)
    assert action.action == "SEARCH_MORE"
    assert action.reason == "SEARCHABLE_CONTEXT_GAP"
    assert action.claim_ids == ["C1"]


def test_multicitation_joint_partial_without_gap_triggers_revise_draft():
    report = _multi_citation_report("PARTIALLY_SUPPORTED", "PARTIALLY_SUPPORTED", "PARTIALLY_SUPPORTED")
    action = propose_recovery(report)
    assert action.action == "REVISE_DRAFT"
    assert action.reason == "DRAFT_CONTENT_NOT_SUPPORTED"
    assert action.claim_ids == ["C1"]


def test_multicitation_joint_contradicted_triggers_revise_draft():
    report = _multi_citation_report("SUPPORTED", "CONTRADICTED", "CONTRADICTED")
    action = propose_recovery(report)
    assert action.action == "REVISE_DRAFT"
    assert action.reason == "DRAFT_CONTENT_NOT_SUPPORTED"
    assert action.claim_ids == ["C1"]

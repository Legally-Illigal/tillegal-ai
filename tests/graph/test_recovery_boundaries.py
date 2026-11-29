"""Pure routing/source/search boundary tests; no external calls."""

from copy import deepcopy

import pytest

from examples.orchestrator_verify_offline import fixture_verified_workflow
from src.applications.tillegal.agents.verify.adapter import canonical_plan
from src.applications.tillegal.agents.verify.faith_search import accept_replacement, find_replacement
from src.applications.tillegal.agents.verify.recovery_policy import RecoveryAction, propose_recovery
from src.applications.tillegal.agents.verify.repair_search import SearchProposal, validate_plan_context
from tests.graph.test_multi_round_workflow import run


@pytest.fixture
def output():
    return run(fixture_verified_workflow())


def test_unknown_legal_gates_do_not_trigger_search(output):
    action = propose_recovery(output.verification_report)
    assert action.action == "STOP"
    assert output.verification_report["overall_status"] == "UNVERIFIED"


@pytest.mark.parametrize(
    "code,action",
    [
        ("GEMINI_RATE_LIMITED", "RETRY_VERIFY"),
        ("GEMINI_AUTHENTICATION_FAILED", "STOP"),
        ("VERIFY_NATIVE_INTEGRITY_ERROR", "STOP"),
        ("GEMINI_TIMEOUT", "STOP"),
    ],
)
def test_retry_uses_precise_finished_attempt_allowlist(output, code, action):
    report = deepcopy(output.verification_report)
    report["errors"] = [{"code": code}]
    assert propose_recovery(report).action == action


def test_same_overall_status_different_reasons_route_differently(output):
    report = deepcopy(output.verification_report)
    semantic = report["claim_reports"][0]["pairs"]["R1"]["semantic"]
    semantic["label"] = "NOT_SUPPORTED"
    assert propose_recovery(report).action == "REVISE_DRAFT"
    semantic.update(label="PARTIALLY_SUPPORTED", missing_conditions=["Thiếu ngoại lệ"])
    assert propose_recovery(report).action == "SEARCH_MORE"


def unavailable_context(summary, carrier):
    from examples.orchestrator_verify_offline import FixtureVerifier
    from src.applications.tillegal.agents.verify.adapter import restore_carrier
    from src.applications.tillegal.agents.verify.agent import VerifyAgent
    from src.applications.tillegal.agents.verify.context import ContextBuilder
    from src.applications.tillegal.agents.verify.contracts import VerifyError

    class Reader:
        def resolve(self, citations):
            raise VerifyError("VERIFY_SOURCE_UNAVAILABLE")

    report = VerifyAgent(FixtureVerifier(), context_builder=ContextBuilder(Reader()), mode="fixture").verify(
        summary, restore_carrier(carrier)
    )
    return {"carrier": carrier, "original_snapshot": {"summary": summary, "carrier": carrier, "report": report}}


def test_source_proposal_unknown_stays_unresolved(output):
    s, c = output.summary_output, output.judge_carrier
    proposal = find_replacement(
        s["claims"][0], s["citations"][0], "CITATION_UNAVAILABLE", unavailable_context(s, c), []
    )
    assert proposal.status == "UNRESOLVED" and proposal.requires_verification
    assert not accept_replacement(s, c, output.verification_report)
    bad = deepcopy(output.verification_report)
    bad["overall_status"] = "VERIFIED"
    with pytest.raises(ValueError):
        accept_replacement(s, c, bad)


def test_source_foreign_or_tampered_carrier_rejected(output):
    s, original = output.summary_output, output.judge_carrier
    context = unavailable_context(s, original)
    context["carrier"] = deepcopy(original)
    context["carrier"]["adapted"]["evidence_map"].clear()
    proposal = find_replacement(s["claims"][0], s["citations"][0], "CITATION_UNAVAILABLE", context, [])
    assert proposal.status == "ERROR"


def test_search_plan_cannot_change_context_or_repeat_query(output):
    s, c = output.summary_output, output.judge_carrier
    plan = canonical_plan(c)
    action = RecoveryAction(action="SEARCH_MORE", reason="GAP", claim_ids=[x["claim_id"] for x in s["claims"]])
    with pytest.raises(ValueError, match="REPEATED"):
        validate_plan_context(
            SearchProposal(status="READY", plan=plan, reason="GAP"),
            s,
            c,
            action,
            [q["text"] for q in plan["subqueries"]],
        )
    plan["subqueries"][0]["text"] = "truy vấn bổ sung chưa chạy"
    plan["original"] = "Câu hỏi khác"
    with pytest.raises(ValueError):
        validate_plan_context(SearchProposal(status="READY", plan=plan, reason="GAP"), s, c, action, [])

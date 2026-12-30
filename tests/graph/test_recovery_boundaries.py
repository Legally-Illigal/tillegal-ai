"""Pure routing/source/search boundary tests; no external calls."""

from copy import deepcopy

import pytest

from examples.orchestrator_verify_offline import fixture_verified_workflow
from src.applications.tillegal.agents.verify.adapter import canonical_plan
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


@pytest.mark.parametrize("explicit_error", [False, True])
def test_source_unavailable_stops_without_replacement(output, explicit_error):
    report = unavailable_context(output.summary_output, output.judge_carrier)["original_snapshot"]["report"]
    if not explicit_error:
        report = deepcopy(output.verification_report)
        report["claim_reports"][0]["verification_status"] = "UNAVAILABLE"
    action = propose_recovery(report)
    assert action.action == "STOP"
    assert action.reason == "SOURCE_UNAVAILABLE_NO_REPLACEMENT"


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


def test_verify_planner_uses_real_feedback_and_deduplicates(output):
    import asyncio
    import json

    from src.applications.tillegal.agents.verify.adapter import restore_carrier
    from src.applications.tillegal.agents.verify.agent import VerifyAgent
    from src.applications.tillegal.agents.verify.repair_search import VerifySearchPlanner
    from tests.graph.test_recovery_workflow import ContextVerifier

    s, c = output.summary_output, output.judge_carrier
    report = VerifyAgent(ContextVerifier(), mode="fixture").verify(s, restore_carrier(c))
    action = propose_recovery(report)
    history = c["adapted"]["judge_input"]["query_text_history"]

    async def complete(**kwargs):
        value = json.loads(kwargs["user"])
        ids = list(value["issues"])
        return json.dumps(
            {
                "reason_code": "GAP_SEARCH",
                "candidates": [
                    {"text": history[0].upper(), "purpose": "question_part", "issue_ids": ids},
                    {"text": "Truy vấn hậu kiểm mới", "purpose": "question_part", "issue_ids": ids},
                ],
            }
        )

    planner = VerifySearchPlanner(complete, "fixture")
    proposal = asyncio.run(planner.plan(s, c, report, action, history))
    assert proposal.status == "READY" and len(proposal.plan["subqueries"]) == 1
    assert proposal.plan["original"] == canonical_plan(c)["original"]
    assert proposal.plan["issues"] == canonical_plan(c)["issues"]


def test_verify_planner_rejects_nonsearchable_action_before_provider(output):
    import asyncio
    from unittest.mock import AsyncMock

    from src.applications.tillegal.agents.verify.repair_search import VerifySearchPlanner

    provider = AsyncMock()
    planner = VerifySearchPlanner(provider, "fixture")
    with pytest.raises(ValueError, match="ACTION_MISMATCH"):
        asyncio.run(
            planner.plan(
                output.summary_output,
                output.judge_carrier,
                output.verification_report,
                RecoveryAction(action="SEARCH_MORE", reason="FORGED"),
                [],
            )
        )
    provider.assert_not_awaited()


@pytest.mark.parametrize("explicit_error", [False, True])
def test_unavailable_source_never_retries_mixed_transient_errors(output, explicit_error):
    report = deepcopy(output.verification_report)
    report["errors"] = [{"code": "GEMINI_RATE_LIMITED"}]
    if explicit_error:
        report["errors"].append({"code": "VERIFY_SOURCE_UNAVAILABLE"})
    else:
        report["claim_reports"][0]["verification_status"] = "UNAVAILABLE"
    action = propose_recovery(report)
    assert action.action == "STOP"
    assert action.reason == "SOURCE_UNAVAILABLE_NO_REPLACEMENT"


def test_removed_action_and_module_are_unavailable():
    import importlib.util

    assert importlib.util.find_spec("src.applications.tillegal.agents.verify.faith_search") is None
    with pytest.raises(ValueError):
        RecoveryAction(action="REPAIR_SOURCE", reason="legacy action")


def test_scan_cap_partial_verify_completes_instead_of_error():
    """A verify run stopped by the citation scan cap (soft code) must complete the
    workflow with a PARTIAL report, not fail it as a technical ERROR."""
    import json

    from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
    from examples.orchestrator_recovery_offline import fixture_recovery_workflow
    from examples.orchestrator_verify_offline import FixtureVerifier
    from src.applications.tillegal.agents.verify.agent import VerifyAgent
    from src.applications.tillegal.agents.verify.contracts import VerifyLimits

    class MergedEvidenceSummary(FixtureSummary):
        """One claim citing both evidences, so citation_ids exceed the scan cap."""

        def generate(self, messages):
            value = json.loads(messages[-1]["content"])
            return json.dumps(
                {
                    "units": [
                        {
                            "text": "Ý minh họa gộp hai nguồn fixture.",
                            "issue_ids": [x["issue_id"] for x in value["query_plan"]["issues"]],
                            "evidence_ids": [e["evidence_id"] for e in value["evidence"]][:2],
                            "statement_type": "source_statement",
                        }
                    ],
                    "limitations": [],
                    "abstain": False,
                }
            )

    class ContextOnlyVerifier(FixtureVerifier):
        """The semantic provider only sees built contexts (the capped prefix)."""

        def assess(self, claim, citations, contexts):
            capped = [c for c in citations if any(c["citation_id"] in ctx.original_citation_ids for ctx in contexts)]
            return super().assess(claim, capped, contexts)

    output = run(
        fixture_recovery_workflow(
            judge=FixtureJudge(2),
            summary_provider=MergedEvidenceSummary(),
            verify_agent=VerifyAgent(ContextOnlyVerifier(), mode="fixture", limits=VerifyLimits(max_citations=1)),
        )
    )
    report = output.verification_report
    assert output.workflow_status == "COMPLETED"
    assert report["run_status"] == "PARTIAL"
    assert any(e["code"] == "VERIFY_CITATION_SCAN_CAP" for e in report["errors"])

"""7B tests run the production graph, fixture providers and actual binding validators."""

import asyncio
import json
from copy import deepcopy

import pytest

from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
from examples.orchestrator_recovery_offline import fixture_recovery_workflow
from examples.orchestrator_verify_offline import FixtureVerifier
from src.applications.tillegal.agents.verify.adapter import canonical_plan
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.contracts import VerifyError
from src.applications.tillegal.agents.verify.integration import check_report
from src.applications.tillegal.agents.verify.repair_search import SearchProposal
from src.applications.tillegal.graphs.multi_round import MultiRoundOutput
from src.framework.runtime.execution_context import ExecutionContext
from tests.graph.test_multi_round_workflow import run


class ContextVerifier(FixtureVerifier):
    def assess(self, claim, citations, contexts):
        assessments, joint, metadata = super().assess(claim, citations, contexts)
        changes = {"label": "PARTIALLY_SUPPORTED", "missing_conditions": ("Thiếu ngoại lệ có thể tìm",)}
        return (
            {rid: a.model_copy(update=changes) for rid, a in assessments.items()},
            (joint.model_copy(update=changes) if joint else None),
            metadata,
        )


class Planner:
    async def plan(self, summary, carrier, report, action, history):
        plan = canonical_plan(carrier)
        plan.update(
            subqueries=[{"text": "bổ sung context hậu kiểm", "purpose": "question_part"}],
            search_objectives=[{"query_index": 0, "issue_indices": [0, 1]}],
        )
        return SearchProposal(status="READY", plan=plan, reason="GAP")


def test_revision_then_verify_new_snapshot():
    output = run(fixture_recovery_workflow())
    assert output.draft_version == 2 and output.summary_output["schema_version"] == "3"
    assert output.recovery_info["counters"]["revision_attempts"] == 1
    assert output.recovery_info["counters"]["verify_passes"] == 2
    assert output.trace.count("verify") == 2
    old, new = output.recovery_info["history"]
    assert old["summary"]["draft_version"] == 1 and new["summary"]["draft_version"] == 2
    assert old["binding"]["draft_sha256"] != new["binding"]["draft_sha256"]
    with pytest.raises(ValueError):
        check_report(new["summary"], new["carrier"], old["report"])
    assert MultiRoundOutput.model_validate_json(output.model_dump_json()) == output


def test_no_repair_needed_only_one_verify():
    output = run(fixture_recovery_workflow(verify_agent=VerifyAgent(FixtureVerifier(), mode="fixture")))
    assert output.trace.count("verify") == 1
    assert output.recovery_info["counters"]["revision_attempts"] == 0


@pytest.mark.parametrize(
    "config,provider,reason",
    [({"max_draft_revisions": 0}, None, "DRAFT_REVISION_BUDGET"), ({}, FixtureSummary(), "REVISION_NO_CHANGE")],
)
def test_revision_budget_or_no_change_retains_version(config, provider, reason):
    output = run(fixture_recovery_workflow(recovery_config=config, summary_provider=provider))
    assert output.draft_version == 1 and output.recovery_info["stop_reason"] == reason
    assert output.trace.count("verify") == 1


def test_search_consumes_remaining_total_budget_and_rebinds():
    output = run(
        fixture_recovery_workflow(
            judge=FixtureJudge(1), search_planner=Planner(), verify_agent=VerifyAgent(ContextVerifier(), mode="fixture")
        )
    )
    assert output.counters.search_rounds_completed == 2, output.recovery_info
    assert output.recovery_info["counters"]["post_search_completed"] == 1
    assert output.trace.count("verify") == 2, output.recovery_info
    old, new = output.recovery_info["history"]
    assert old["summary"]["answer_draft"] == new["summary"]["answer_draft"]
    assert old["summary"]["draft_version"] == new["summary"]["draft_version"] == 1
    assert old["binding"]["carrier_sha256"] != new["binding"]["carrier_sha256"]
    assert set(old["carrier"]["adapted"]["evidence_map"]) < set(new["carrier"]["adapted"]["evidence_map"])


def test_no_search_after_three_rounds():
    output = run(
        fixture_recovery_workflow(
            judge=FixtureJudge(99),
            config={"max_search_rounds": 3},
            search_planner=Planner(),
            verify_agent=VerifyAgent(ContextVerifier(), mode="fixture"),
        )
    )
    assert output.counters.search_rounds_completed == 3
    assert output.recovery_info["stop_reason"] == "TOTAL_SEARCH_BUDGET"
    assert output.recovery_info["counters"]["post_search_attempts"] == 0


def test_no_new_context_stops_without_extra_judge(monkeypatch):
    fixture = fixture_recovery_workflow(
        judge=FixtureJudge(1), search_planner=Planner(), verify_agent=VerifyAgent(ContextVerifier(), mode="fixture")
    )
    fixture[2].same_evidence = True
    output = run(fixture)
    assert output.counters.search_rounds_completed == 2
    assert output.counters.judge_attempts == 1
    assert output.recovery_info["stop_reason"] == "NO_NEW_RECOVERY_CONTEXT"
    assert output.verify_binding == output.recovery_info["history"][0]["binding"]


def test_retry_finished_transient_error_once():
    class TransientVerifier(FixtureVerifier):
        calls = 0

        def assess(self, *args):
            self.calls += 1
            if self.calls <= 2:
                raise VerifyError("GEMINI_RATE_LIMITED")
            return super().assess(*args)

    output = run(fixture_recovery_workflow(verify_agent=VerifyAgent(TransientVerifier(), mode="fixture")))
    assert output.recovery_info["counters"]["verify_retries"] == 1
    assert output.verification_status == "COMPLETE"
    assert output.workflow_status == "COMPLETED"


def test_auth_error_does_not_retry():
    class AuthVerifier(FixtureVerifier):
        def assess(self, *args):
            raise VerifyError("GEMINI_AUTHENTICATION_FAILED")

    output = run(fixture_recovery_workflow(verify_agent=VerifyAgent(AuthVerifier(), mode="fixture")))
    assert output.workflow_status == "ERROR"
    assert output.recovery_info["counters"]["verify_retries"] == 0


def test_two_requests_keep_histories_separate():
    workflow, question, *_ = fixture_recovery_workflow()

    async def execute():
        return await asyncio.gather(
            *[workflow.execute(question, ExecutionContext(run_id=f"r{i}", request_id=f"q{i}")) for i in range(2)]
        )

    a, b = asyncio.run(execute())
    assert a.draft_version == b.draft_version == 2
    assert a.verify_binding["request_id"] != b.verify_binding["request_id"]
    assert a.recovery_info["history"][0]["binding"]["request_id"] == "q0"
    assert b.recovery_info["history"][0]["binding"]["request_id"] == "q1"


def test_history_or_verdict_tamper_is_rejected():
    output = run(fixture_recovery_workflow()).model_dump(mode="json")
    output["recovery_info"]["history"][0]["report"]["overall_status"] = "VERIFIED"
    with pytest.raises(ValueError):
        MultiRoundOutput.model_validate(output)


def test_source_unavailable_preserves_snapshot_without_planner_or_extra_search():
    from unittest.mock import AsyncMock

    from examples.orchestrator_recovery_offline import FixtureUnavailableReader
    from src.applications.tillegal.agents.verify.context import ContextBuilder

    planner = Planner()
    planner.plan = AsyncMock(side_effect=AssertionError("unexpected source Search"))
    fixture = fixture_recovery_workflow(
        judge=FixtureJudge(1),
        search_planner=planner,
        verify_agent=VerifyAgent(
            FixtureVerifier(), context_builder=ContextBuilder(FixtureUnavailableReader()), mode="fixture"
        ),
    )
    output = run(fixture)
    counts = output.recovery_info["counters"]
    assert counts["post_search_attempts"] == counts["post_search_completed"] == 0
    assert output.trace.count("verify") == 1
    assert output.recovery_info["stop_reason"] == "SOURCE_UNAVAILABLE_NO_REPLACEMENT"
    (original,) = output.recovery_info["history"]
    assert output.summary_output == original["summary"] and output.draft_version == 1
    assert output.verify_binding == original["binding"]
    assert output.verification_report == original["report"]
    assert output.workflow_status == "ERROR"
    assert output.counters.search_rounds_completed == 1
    planner.plan.assert_not_awaited()


def test_partial_search_is_recorded_but_not_verified_as_complete():
    from src.applications.tillegal.retrieval.errors import RetrievalErrorDetail

    fixture = fixture_recovery_workflow(
        judge=FixtureJudge(1), search_planner=Planner(), verify_agent=VerifyAgent(ContextVerifier(), mode="fixture")
    )
    original_search = fixture[2].search

    async def failure(request):
        response = await original_search(request)
        if len(fixture[2].calls) > 1:
            return response.model_copy(
                update={
                    "status": "FAILED",
                    "evidence": (),
                    "error": RetrievalErrorDetail(
                        category="DATABASE_FAILURE", code="FIXTURE_FAILED", stage="search", message="fixture"
                    ),
                }
            )
        return response

    fixture[2].search = failure
    output = run(fixture)
    assert output.counters.search_rounds_completed == 2
    assert output.search_rounds[-1]["native_state"]["completeness"] == "FAILED"
    assert output.trace.count("verify") == 1 and output.workflow_status == "ERROR"
    assert output.recovery_info["stop_reason"] == "RECOVERY_SEARCH_INCOMPLETE"


def test_repair_mode_requires_verify():
    from src.applications.tillegal.graphs.multi_round import MultiRoundWorkflow

    with pytest.raises(ValueError, match="RECOVERY_REQUIRES_VERIFY"):
        MultiRoundWorkflow(None, None, None, None, recovery_config={})


def test_no_new_search_plan_is_terminal_without_hidden_search():
    class EmptyPlanner:
        async def plan(self, *args):
            return SearchProposal(status="NO_NEW_PLAN", reason="NO_NEW_QUERY")

    output = run(
        fixture_recovery_workflow(
            judge=FixtureJudge(1),
            search_planner=EmptyPlanner(),
            verify_agent=VerifyAgent(ContextVerifier(), mode="fixture"),
        )
    )
    assert output.counters.search_rounds_completed == 1
    assert output.recovery_info["counters"]["post_search_attempts"] == 1
    assert output.recovery_info["counters"]["post_search_completed"] == 0
    assert output.recovery_info["stop_reason"] == "NO_NEW_RECOVERY_QUERY"


def test_invalid_revision_retains_bound_old_snapshot():
    class BadSummary(FixtureSummary):
        def generate(self, messages):
            if json.loads(messages[-1]["content"]).get("previous_draft"):
                return "invalid-json"
            return super().generate(messages)

    output = run(fixture_recovery_workflow(summary_provider=BadSummary()))
    assert output.workflow_status == "ERROR" and output.draft_version == 1
    assert output.verify_binding == output.recovery_info["history"][0]["binding"]
    assert output.recovery_info["counters"]["revision_attempts"] == 1


@pytest.mark.parametrize("cancel", [True, False])
@pytest.mark.parametrize("stage", ["revision", "verify_search_plan", "verify_retry", "second_verify"])
def test_recovery_stages_respect_shared_deadline_and_cancellation(cancel, stage):
    from src.framework.runtime.cancellation import ExecutionCancelledError

    seen = []

    async def execute():
        entered, release = asyncio.Event(), asyncio.Event()
        verify_starts = 0

        async def sink(event):
            nonlocal verify_starts
            seen.append(deepcopy(event))
            if event["stage"] == "verify" and event["phase"] == "started":
                verify_starts += 1
            target = event["stage"] == stage or (
                stage == "second_verify" and event["stage"] == "verify" and verify_starts == 2
            )
            if target and event["phase"] == "started":
                entered.set()
                await release.wait()

        kwargs = {"audit_sink": sink}
        if stage == "verify_search_plan":
            kwargs.update(
                judge=FixtureJudge(1),
                search_planner=Planner(),
                verify_agent=VerifyAgent(ContextVerifier(), mode="fixture"),
            )
        if stage == "verify_retry":

            class Transient(FixtureVerifier):
                def assess(self, *args):
                    raise VerifyError("GEMINI_RATE_LIMITED")

            kwargs["verify_agent"] = VerifyAgent(Transient(), mode="fixture")
        workflow, question, *_ = fixture_recovery_workflow(**kwargs)
        context = ExecutionContext(run_id="interrupt", request_id="interrupt")
        task = asyncio.create_task(workflow.execute(question, context, timeout_seconds=4))
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            if cancel:
                context.cancellation_token.cancel("fixture")
            with pytest.raises(ExecutionCancelledError if cancel else TimeoutError):
                await task
            assert not any(e["stage"] == "finalize" for e in seen)
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(execute())


def test_retry_budget_is_not_reset_after_verify():
    class AlwaysTransient(FixtureVerifier):
        def assess(self, *args):
            raise VerifyError("GEMINI_RATE_LIMITED")

    output = run(fixture_recovery_workflow(verify_agent=VerifyAgent(AlwaysTransient(), mode="fixture")))
    assert output.trace.count("verify") == 2
    assert output.recovery_info["counters"]["verify_retries"] == 1
    assert output.recovery_info["stop_reason"] == "VERIFY_RETRY_BUDGET"
    assert output.workflow_status == "ERROR"


def test_recovery_schema_cannot_drop_history():
    output = run(fixture_recovery_workflow()).model_dump(mode="json")
    output["recovery_info"] = None
    with pytest.raises(ValueError, match="SCHEMA_MISMATCH"):
        MultiRoundOutput.model_validate(output)


def test_removed_source_counters_are_rejected():
    output = run(fixture_recovery_workflow()).model_dump(mode="json")
    output["recovery_info"]["counters"].update(source_accepted=1, source_candidates=1, source_attempts=1)
    with pytest.raises(ValueError, match="extra_forbidden"):
        MultiRoundOutput.model_validate(output)


@pytest.mark.parametrize("legacy_kind", [False, True])
def test_legacy_recovery_artifacts_cannot_reactivate_source_repair(legacy_kind):
    output = run(fixture_recovery_workflow()).model_dump(mode="json")
    if legacy_kind:
        output["recovery_info"]["history"][0]["kind"] = "source_candidate"
        match = "HISTORY_KIND_UNSUPPORTED"
    else:
        output["schema_version"] = "recovery-workflow-v1"
        match = "RECOVERY_V1_UNSUPPORTED"
    with pytest.raises(ValueError, match=match):
        MultiRoundOutput.model_validate(output)


def test_removed_source_repair_config_rejected():
    from src.applications.tillegal.graphs.recovery import RecoveryConfig

    with pytest.raises(ValueError, match="extra_forbidden"):
        RecoveryConfig(max_source_repairs=1)


@pytest.mark.parametrize("total_limit,verify_limit,expected", [(5, 2, 5), (4, 2, 4), (5, 1, 4)])
def test_separate_judge_verify_search_budgets(monkeypatch, total_limit, verify_limit, expected):
    from examples.evidence_multiround_offline import source
    from scripts.run_multiround import search_usage

    class UniquePlanner(Planner):
        async def plan(self, summary, carrier, report, action, history):
            proposal = await super().plan(summary, carrier, report, action, history)
            proposal.plan["subqueries"][0]["text"] += " " + str(len(history))
            return proposal

    fixture = fixture_recovery_workflow(
        judge=FixtureJudge(99),
        search_planner=UniquePlanner(),
        verify_agent=VerifyAgent(ContextVerifier(), mode="fixture"),
        config={"max_search_rounds": total_limit, "max_judge_searches": 2},
        recovery_config={"max_post_verify_searches": verify_limit},
    )
    retrieval = fixture[2]
    original_search = retrieval.search

    async def growing_search(request):
        response = await original_search(request)
        items = (source(1), source(len(retrieval.calls) + 1, rank=2))
        return response.model_copy(update={"evidence": items})

    monkeypatch.setattr(retrieval, "search", growing_search)
    output = run(fixture)
    assert output.counters.search_rounds_completed == expected, (
        output.stop_reason,
        output.recovery_info["stop_reason"],
        output.errors,
    )
    assert output.counters.refine_calls == 2
    assert output.recovery_info["counters"]["post_search_completed"] == expected - 3
    assert search_usage(output) == {"initial": 1, "after_judge": 2, "after_verify": expected - 3, "total": expected}


def test_recovery_withdrawn_draft_source_preserves_bound_report_without_internal_error():
    class WithdrawingJudge(FixtureJudge):
        calls = 0

        def generate(self, messages):
            self.calls += 1
            result = json.loads(super().generate(messages))
            if self.calls == 1:
                self.old_ids = set(result["usable_evidence_ids"])
            if self.calls > 1:
                # Keep only new sources, withdrawing all old draft citations.
                kept = [eid for eid in result["usable_evidence_ids"] if eid not in self.old_ids]
                assert kept
                result["usable_evidence_ids"] = kept
                for check in result["issue_checks"]:
                    check["evidence_ids"] = kept
            return json.dumps(result)

    output = run(fixture_recovery_workflow(
        judge=WithdrawingJudge(1), search_planner=Planner(),
        verify_agent=VerifyAgent(ContextVerifier(), mode="fixture"),
    ))
    assert output.recovery_info["stop_reason"] == "RECOVERY_DRAFT_SOURCES_CHANGED"
    assert output.workflow_status == "COMPLETED"
    assert "RECOVERY_INVALID_PROPOSAL" not in output.errors
    old = output.recovery_info["history"][0]
    assert output.summary_output == old["summary"]
    assert output.verification_report == old["report"]
    assert output.verify_binding == old["binding"]
    assert output.trace.count("verify") == 1
    from src.applications.tillegal.graphs.display import render_workflow_display

    assert "Đánh giá nguồn sau tìm kiếm bổ sung đã thay đổi" in render_workflow_display(output)

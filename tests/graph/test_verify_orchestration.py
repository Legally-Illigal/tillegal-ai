"""7A real graph integration, isolated fixtures and bounded interruption."""

import asyncio
import threading
from copy import deepcopy

import pytest
from pydantic import ValidationError

from examples.orchestrator_multiround_offline import FixtureJudge
from examples.orchestrator_verify_offline import FixtureVerifier, fixture_verified_workflow
from src.applications.tillegal.agents.verify.adapter import canonical_plan
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.graphs.multi_round import MultiRoundOutput
from src.framework.runtime.cancellation import ExecutionCancelledError
from src.framework.runtime.execution_context import ExecutionContext
from tests.graph.test_multi_round_workflow import run, setup


@pytest.mark.parametrize("full_at,rounds", [(1, 1), (2, 2), (99, 3)])
def test_verify_follows_final_summary_only(full_at, rounds):
    fixture = fixture_verified_workflow(judge=FixtureJudge(full_at))
    output = run(fixture)
    assert output.counters.search_rounds_completed == rounds
    assert output.trace[-3:] == ["summary", "verify", "finalize"]
    assert output.trace.count("verify") == 1
    assert output.workflow_status == "COMPLETED" and output.verification_status == "COMPLETE"
    assert output.verification_report["overall_status"] == "UNVERIFIED"
    assert output.verification_report["whole_response_verified"] is False
    assert output.summary_output["status"] == "DRAFT_UNVERIFIED"
    assert output.verify_binding["draft_version"] == 1
    if full_at == 99:
        assert output.judge_status == "INSUFFICIENT" and "JUDGE_INSUFFICIENT" in output.limitations
    assert MultiRoundOutput.model_validate_json(output.model_dump_json()) == output


def test_canonical_plan_restores_multiround_and_single():
    from tests.unit.applications.tillegal.test_summary_native import value

    single = value()["carrier"]
    assert canonical_plan(single)["original"] == single["adapted"]["judge_input"]["question"]
    multi = run(fixture_verified_workflow()).judge_carrier
    assert canonical_plan(multi) == multi["adapted"]["native_context"]["aggregate"]["canonical_plan"]


@pytest.mark.parametrize("field", ["request_id", "as_of_date", "draft_version", "draft_sha256", "carrier_sha256"])
def test_finalize_rejects_wrong_binding(field):
    output = run(fixture_verified_workflow()).model_dump(mode="json")
    output["verification_report"]["binding"][field] = "other"
    with pytest.raises((ValidationError, ValueError)):
        MultiRoundOutput.model_validate(output)


def test_technical_verify_failure_and_disabled_compatibility():
    failed = run(fixture_verified_workflow(verify_agent=VerifyAgent()))
    assert failed.workflow_status == "ERROR" and failed.verification_status == "PARTIAL"
    assert failed.summary_output["status"] == "DRAFT_UNVERIFIED"
    disabled = run(setup())
    assert disabled.verification_status == "NOT_RUN" and "verify" not in disabled.trace


def test_summary_abstention_skips_semantics(monkeypatch):
    from src.applications.tillegal.agents.response.agent import SummaryAgent

    original = SummaryAgent.summarize

    def abstain(self, value, **kwargs):
        from src.applications.tillegal.agents.response.renderer import render_draft

        return render_draft(value, {"units": [], "limitations": [], "abstain": True}, [])

    monkeypatch.setattr(SummaryAgent, "summarize", abstain)
    output = run(fixture_verified_workflow())
    assert output.verification_status == "SKIPPED"
    assert output.verification_report["claim_reports"] == []
    monkeypatch.setattr(SummaryAgent, "summarize", original)


def test_concurrent_requests_keep_binding():
    workflow, question, *_ = fixture_verified_workflow()

    async def execute():
        return await asyncio.gather(
            *[workflow.execute(question, ExecutionContext(run_id=f"run-{i}", request_id=f"req-{i}")) for i in range(2)]
        )

    a, b = asyncio.run(execute())
    assert a.verify_binding["request_id"] == "req-0" and b.verify_binding["request_id"] == "req-1"
    assert a.verify_binding["carrier_sha256"] != b.verify_binding["carrier_sha256"]


@pytest.mark.parametrize("cancel", [True, False])
def test_verify_interruption_no_late_finalization(cancel):
    started, release = threading.Event(), threading.Event()

    class SlowVerify(VerifyAgent):
        def verify(self, summary, carrier=None):
            started.set()
            assert release.wait(3)
            return super().verify(summary, carrier)

    agent = SlowVerify(FixtureVerifier(), mode="fixture")
    events = []

    async def sink(event):
        events.append(deepcopy(event))

    workflow, question, *_ = fixture_verified_workflow(verify_agent=agent, audit_sink=sink)

    async def execute():
        context = ExecutionContext(run_id="slow", request_id="slow")
        task = asyncio.create_task(workflow.execute(question, context, timeout_seconds=2 if cancel else 0.3))
        try:
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(0.005)
            assert started.is_set()
            if cancel:
                context.cancellation_token.cancel("fixture")
            with pytest.raises(ExecutionCancelledError if cancel else TimeoutError):
                await task
            assert not any(e["stage"] == "finalize" for e in events)
        finally:
            release.set()
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(execute())


def test_invalid_is_verification_result_not_execution_failure():
    from src.applications.tillegal.agents.verify.context import ContextBuilder

    class WrongSource:
        def resolve(self, citations):
            return {c["citation_id"]: {"state": "WRONG_SOURCE"} for c in citations}

    agent = VerifyAgent(FixtureVerifier(), context_builder=ContextBuilder(WrongSource()), mode="fixture")
    output = run(fixture_verified_workflow(verify_agent=agent))
    assert output.workflow_status == "COMPLETED"
    assert output.verification_report["run_status"] == "COMPLETE"
    assert output.verification_report["overall_status"] == "INVALID"


def test_application_receives_canonical_user_facts(monkeypatch):
    import json

    from examples.orchestrator_multiround_offline import FixtureSummary

    captured = []
    original = FixtureSummary.generate

    def application(self, messages):
        value = json.loads(original(self, messages))
        for unit in value["units"]:
            unit["statement_type"] = "application"
        return json.dumps(value)

    class Recorder(FixtureVerifier):
        def assess(self, claim, citations, contexts):
            captured.append(deepcopy(claim))
            return super().assess(claim, citations, contexts)

    monkeypatch.setattr(FixtureSummary, "generate", application)
    output = run(fixture_verified_workflow(verify_agent=VerifyAgent(Recorder(), mode="fixture")))
    assert output.verification_status == "COMPLETE"
    assert captured and all("supplied_facts" in claim for claim in captured)
    assert not any(e["code"] == "VERIFY_INTERNAL_ERROR" for e in output.verification_report["errors"])


def test_bad_verify_configuration_rejected():
    from src.applications.tillegal.graphs.multi_round import MultiRoundWorkflow

    with pytest.raises(ValueError, match="QA_VERIFY_AGENT_REQUIRED"):
        MultiRoundWorkflow(None, None, None, None, verify_agent=object())

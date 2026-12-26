"""Invalid model references remain rejected; retries use existing shared budgets."""

import asyncio
import json

import pytest

from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
from examples.orchestrator_verify_offline import fixture_verified_workflow
from src.framework.runtime.execution_context import ExecutionContext


@pytest.mark.parametrize("always_bad,budget,expected_calls", [(False, 1, 2), (True, 1, 2), (True, 0, 1)])
def test_reference_retry_is_bounded(always_bad, budget, expected_calls, monkeypatch):
    # Salvage is disabled here to exercise the raw retry loop: an invalid
    # reference that cannot be salvaged must stay bounded by the retry budget.
    import src.applications.tillegal.agents.response.schemas as resp_schemas

    monkeypatch.setattr(resp_schemas, "salvage_scope_violations", lambda *args, **kwargs: None)

    class Provider(FixtureSummary):
        def generate(self, messages):
            result = json.loads(super().generate(messages))
            if always_bad or len(self.inputs) == 1:
                result["units"][0]["evidence_ids"] = ["foreign-id"]
            return json.dumps(result)

    async def execute():
        provider = Provider()
        workflow, question, *_ = fixture_verified_workflow(
            judge=FixtureJudge(1), summary_provider=provider, config={"max_summary_retries": budget}
        )
        output = await workflow.execute(question, ExecutionContext(request_id="refs", run_id="refs"))
        return output, provider

    output, provider = asyncio.run(execute())
    assert len(provider.inputs) == expected_calls
    assert output.counters.summary_retries == expected_calls - 1
    assert provider.inputs[0]["allowed_references"]["evidence_ids"]
    if always_bad:
        assert output.workflow_status == "ERROR"
        assert output.verification_status == "NOT_RUN"
        assert output.summary_telemetry["reference_diagnostics"] == [
            {"unit_index": 0, "invalid_issue_count": 0, "invalid_evidence_count": 1}
        ]
    else:
        assert output.workflow_status == "COMPLETED"
        assert output.verification_status == "COMPLETE"


@pytest.mark.parametrize("budget", [0, 3])
def test_invalid_reference_is_salvaged_on_first_call(budget):
    """An invalid reference is deterministically dropped (never published)
    without spending any retry budget."""

    class Provider(FixtureSummary):
        def generate(self, messages):
            result = json.loads(super().generate(messages))
            result["units"][0]["evidence_ids"] = ["foreign-id"]
            return json.dumps(result)

    async def execute():
        provider = Provider()
        workflow, question, *_ = fixture_verified_workflow(
            judge=FixtureJudge(1), summary_provider=provider, config={"max_summary_retries": budget}
        )
        output = await workflow.execute(question, ExecutionContext(request_id="refs", run_id="refs"))
        return output, provider

    output, provider = asyncio.run(execute())
    assert len(provider.inputs) == 1
    assert output.counters.summary_retries == 0
    assert output.workflow_status == "COMPLETED"
    assert output.summary_telemetry["scope_salvage"] == {"relabeled_units": [], "dropped_units": [0]}
    assert "foreign-id" not in json.dumps(output.summary_output)


@pytest.mark.parametrize("budget,expected_calls", [(0, 1), (1, 2), (3, 2)])
def test_scope_retry_feedback_and_limit(monkeypatch, budget, expected_calls):
    from src.applications.tillegal.agents.response import agent as summary_module
    from src.applications.tillegal.agents.response.schemas import SummaryError

    def reject(*args, **kwargs):
        raise SummaryError("SUMMARY_CONTEXT_SCOPE_REQUIRED", {"unit_index": 0, "rule": "TEST_SCOPE"})

    monkeypatch.setattr(summary_module, "validate_llm_output", reject)

    async def execute():
        provider = FixtureSummary()
        workflow, question, *_ = fixture_verified_workflow(
            judge=FixtureJudge(1), summary_provider=provider, config={"max_summary_retries": budget}
        )
        return await workflow.execute(question, ExecutionContext(request_id="scope", run_id="scope")), provider

    result, provider = asyncio.run(execute())
    assert len(provider.inputs) == expected_calls
    assert result.workflow_status == "ERROR"
    assert result.verification_status == "NOT_RUN"
    if expected_calls == 2:
        assert provider.inputs[1]["correction_feedback"]["diagnostic"]["rule"] == "TEST_SCOPE"
        assert (
            result.summary_telemetry["prior_attempt_diagnostics"][0]["error_code"] == "SUMMARY_CONTEXT_SCOPE_REQUIRED"
        )

"""Classified provider transient retries preserve round/archive and all failure audit."""

from copy import deepcopy

import pytest

from examples.orchestrator_multiround_offline import FixtureJudge
from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.context_pack import PackingError
from tests.graph.test_judge_context_pack_workflow import execute, workflow


@pytest.mark.parametrize("code", ["GEMINI_SERVICE_UNAVAILABLE", "GEMINI_RATE_LIMITED"])
def test_round_two_transient_retries_same_archive_without_another_search(monkeypatch, code):
    seen = []

    async def batches(base, judge, packer, emit, **kwargs):
        seen.append(deepcopy(base.native_context["aggregate"]))
        if len(seen) == 2:
            raise PackingError(
                code,
                {
                    "failure_stage": "provider",
                    "provider_calls": 1,
                    "provider": {"http_status": 503},
                    "final_verdict_available": False,
                },
            )
        result = JudgeAgent(FixtureJudge(2)).evaluate(base.judge_input)
        return NativeJudgeResult(base, result, {"stage": "output", "provider_calls": 1})

    monkeypatch.setattr("src.applications.tillegal.agents.judge.related_batches.assess_batches", batches)
    configured = workflow(mode="batch")
    output = execute(configured)
    assert output.workflow_status == "COMPLETED" and not output.errors
    assert output.counters.search_rounds_completed == 2 and len(configured[2]) == 2
    assert output.counters.judge_attempts == 3 and output.counters.judge_retries == 1
    assert seen[1] == seen[2]
    assert output.judge_carrier["adapted"]["judge_input"]["search_rounds_completed"] == 2
    failed = [e for e in output.events if e["stage"] == "judge" and e["phase"] == "failed"]
    assert any(e["code"] == code and e.get("diagnostic", {}).get("provider") == {"http_status": 503} for e in failed)


@pytest.mark.parametrize(
    "code,stage,expected_calls",
    [
        ("GEMINI_SERVICE_UNAVAILABLE", "provider", 2),
        ("GEMINI_PERMISSION_DENIED", "provider", 1),
        ("JUDGE_PACK_COUNTER_ERROR", "counter", 1),
        ("GEMINI_SERVICE_UNAVAILABLE", "counter", 1),
        ("GEMINI_TIMEOUT", "provider", 1),
    ],
)
def test_budget_exhausted_and_nonprovider_errors_do_not_retry_forever(monkeypatch, code, stage, expected_calls):
    seen = []

    async def batches(base, judge, packer, emit, **kwargs):
        seen.append(deepcopy(base.native_context))
        raise PackingError(code, {"failure_stage": stage, "provider_calls": 1})

    monkeypatch.setattr("src.applications.tillegal.agents.judge.related_batches.assess_batches", batches)
    output = execute(workflow(mode="batch"))
    assert len(seen) == expected_calls
    assert output.workflow_status == "ERROR" and output.errors == [code]
    assert output.judge_carrier is None and output.summary_output is None
    assert output.counters.judge_retries == expected_calls - 1
    assert output.counters.search_rounds_completed == 1

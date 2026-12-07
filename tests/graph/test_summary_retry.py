"""Summary retries/replay preserve evidence and never restart retrieval."""

import asyncio
import json

import pytest

from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
from src.applications.tillegal.agents.judge.support import GenerationError
from tests.graph.test_multi_round_workflow import run, setup


@pytest.mark.parametrize("code", ["GEMINI_SERVICE_UNAVAILABLE", "GEMINI_RATE_LIMITED"])
def test_summary_transient_retry_same_payload_without_retrieval(code):
    summary = FixtureSummary()
    actual = summary.generate
    inputs = []

    def generate(messages):
        inputs.append(json.loads(messages[-1]["content"]))
        if len(inputs) == 1:
            raise GenerationError(code)
        return actual(messages)

    summary.generate = generate
    configured = setup(judge=FixtureJudge(1), summary=summary, config={"retry_backoff_seconds": 0.0})
    result = run(configured)
    assert result.workflow_status == "COMPLETED" and result.stop_reason == "judge_sufficient"
    assert result.counters.summary_attempts == 2 and result.counters.summary_retries == 1
    assert len(configured[2].calls) == len(configured[3].inputs) == 1
    assert inputs[0] == inputs[1] and not result.errors
    assert result.draft_version == 1


@pytest.mark.parametrize("code", ["GEMINI_PERMISSION_DENIED", "SUMMARY_PROVIDER_TIMEOUT", "INVALID_OUTPUT_SCHEMA"])
def test_summary_terminal_errors_not_retried(code):
    summary = FixtureSummary()
    summary.generate = lambda messages: (_ for _ in ()).throw(GenerationError(code))
    result = run(setup(judge=FixtureJudge(1), summary=summary))
    assert result.workflow_status == "ERROR" and result.stop_reason == "summary_error"
    assert result.counters.summary_attempts == 1 and result.counters.summary_retries == 0


def test_summary_retry_exhaustion_is_error():
    summary = FixtureSummary()
    summary.generate = lambda messages: (_ for _ in ()).throw(GenerationError("GEMINI_SERVICE_UNAVAILABLE"))
    result = run(setup(judge=FixtureJudge(1), summary=summary, config={"retry_backoff_seconds": 0.0}))
    assert result.workflow_status == "ERROR" and result.counters.summary_attempts == 2
    assert result.counters.summary_retries == 1 and result.errors == ["GEMINI_SERVICE_UNAVAILABLE"]


def test_replay_validates_existing_carrier_without_env_or_search(tmp_path, monkeypatch, capsys):
    from scripts import retry_summary

    configured = setup(judge=FixtureJudge(1))
    output = run(configured)
    (tmp_path / "output.json").write_text(output.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(retry_summary, "live", lambda *args: pytest.fail("no live call"))
    assert retry_summary.main(["--from-run", str(tmp_path), "--check-only"]) == 0
    value, _ = retry_summary.prepare(tmp_path)
    result, telemetry = asyncio.run(retry_summary.replay(value, FixtureSummary()))
    assert result["status"] == "DRAFT_UNVERIFIED" and telemetry["provider_calls"] == 1
    assert "summary_ready" in capsys.readouterr().out


@pytest.mark.parametrize("service_call,always_invalid", [(1, False), (2, False), (1, True), (2, True)])
def test_service_and_contract_have_separate_bounded_retries(monkeypatch, service_call, always_invalid):
    from src.applications.tillegal.agents.response import agent as summary_module
    from src.applications.tillegal.agents.response.schemas import SummaryError

    validate = summary_module.validate_llm_output
    validations = []

    def check(*args, **kwargs):
        validations.append(True)
        if always_invalid or len(validations) == 1:
            raise SummaryError("SUMMARY_CONTEXT_SCOPE_REQUIRED", {"rule": "TEST_VERBATIM"})
        return validate(*args, **kwargs)

    monkeypatch.setattr(summary_module, "validate_llm_output", check)
    provider = FixtureSummary()
    generate = provider.generate
    calls = []

    def invoke(messages):
        calls.append(json.loads(messages[-1]["content"]))
        if len(calls) == service_call:
            raise GenerationError("GEMINI_SERVICE_UNAVAILABLE")
        return generate(messages)

    provider.generate = invoke
    configured = setup(judge=FixtureJudge(1), summary=provider, config={"retry_backoff_seconds": 0.0})
    result = run(configured)
    assert len(calls) == result.counters.summary_attempts == 3
    assert result.counters.summary_retries == 2
    assert result.workflow_status == ("ERROR" if always_invalid else "COMPLETED")
    assert calls[2]["correction_feedback"]["diagnostic"]["rule"] == "TEST_VERBATIM"
    assert len(result.summary_telemetry["prior_attempt_diagnostics"]) == 2
    assert len(configured[2].calls) == len(configured[3].inputs) == 1

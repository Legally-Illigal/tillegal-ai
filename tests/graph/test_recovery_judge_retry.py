"""Recovery judge self-correction retry on output-contract violations."""

import asyncio
from types import SimpleNamespace

from examples.evidence_multiround_offline import REQUEST_ID, fixture_rounds
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds
from src.applications.tillegal.graphs.recovery import assess_recovery_sources


def _archive():
    plan, options, rounds = fixture_rounds()
    return accumulate_rounds(rounds, request_id=REQUEST_ID, canonical_plan=plan, options=options)


def _nodes(evaluate):
    judge_agent = SimpleNamespace(context_packer=None, evaluate=evaluate)
    config = SimpleNamespace(judge_context_pack_enabled=False, judge_context_mode="batch")
    return SimpleNamespace(config=config, judge_agent=judge_agent)


def _state():
    return {"run_id": "test-run", "judge_carrier": None, "aggregate": _archive()}


def test_contract_error_triggers_one_correction_retry():
    calls = []

    def evaluate(judge_input, telemetry=None, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            telemetry.update({"stage": "output", "contract_validation_error": "INVALID_OUTPUT_CONSISTENCY"})
            return {"status": "ERROR", "error_code": "INVALID_OUTPUT_CONSISTENCY"}
        telemetry.update({"stage": "output"})
        return {"status": "SUFFICIENT", "issue_checks": []}

    carrier = asyncio.run(assess_recovery_sources(_nodes(evaluate), _state()))
    assert len(calls) == 2
    assert calls[1].get("correction_code") == "INVALID_OUTPUT_CONSISTENCY"
    assert carrier.judge_result["status"] == "SUFFICIENT"


def test_provider_error_does_not_retry():
    calls = []

    def evaluate(judge_input, telemetry=None, **kwargs):
        calls.append(kwargs)
        telemetry.update({"stage": "provider", "error_code": "GEMINI_RATE_LIMITED"})
        return {"status": "ERROR", "error_code": "GEMINI_RATE_LIMITED"}

    carrier = asyncio.run(assess_recovery_sources(_nodes(evaluate), _state()))
    assert len(calls) == 1
    assert carrier.judge_result["status"] == "ERROR"

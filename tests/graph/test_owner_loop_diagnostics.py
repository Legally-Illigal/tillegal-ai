"""Safe HTTP diagnostics across the sync bridge, without live model calls."""

import asyncio

import pytest

from examples.evidence_multiround_offline import REQUEST_ID, fixture_rounds
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider
from src.framework.llm.providers.gemini_adapter import GeminiProviderError


@pytest.mark.parametrize(
    "code,status",
    [
        ("GEMINI_SERVICE_UNAVAILABLE", 503),
        ("GEMINI_SERVICE_UNAVAILABLE", 500),
        ("GEMINI_RATE_LIMITED", 429),
        ("GEMINI_AUTHENTICATION_FAILED", 401),
    ],
)
def test_http_status_survives_into_judge_telemetry(code, status):
    async def scenario():
        async def complete(**kwargs):
            raise GeminiProviderError(code, status)

        plan, options, rounds = fixture_rounds()
        archive = accumulate_rounds(rounds, request_id=REQUEST_ID, canonical_plan=plan, options=options)
        adapted = adapt_rounds(archive)
        bridge = OwnerLoopProvider(complete, "fixture", asyncio.get_running_loop(), OUTPUT_SCHEMA, OUTPUT_SCHEMA)
        telemetry = {}
        result = await asyncio.to_thread(JudgeAgent(bridge).evaluate, adapted.judge_input, telemetry=telemetry)
        assert result["error_code"] == code
        assert telemetry["provider"] == {"http_status": status}
        assert telemetry["stage"] == "provider" and telemetry["provider_calls"] == 1

    asyncio.run(scenario())

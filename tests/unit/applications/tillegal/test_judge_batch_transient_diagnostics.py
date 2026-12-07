"""Real batch provider boundary, fake provider only."""

import asyncio

import pytest

from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingError
from src.applications.tillegal.agents.judge.related_batches import assess_batches
from src.applications.tillegal.agents.judge.support import GenerationError
from tests.unit.applications.tillegal.test_judge_context_pack import PROFILE, fake_counter
from tests.unit.applications.tillegal.test_related_judge_batches import base_sources


def test_provider_error_is_distinguished_from_planning_failure():
    class Broken:
        def generate_prepared(self, request):
            exc = GenerationError("GEMINI_SERVICE_UNAVAILABLE")
            exc.metadata = {"http_status": 503, "private_unapproved": "do not propagate"}
            raise exc

    async def scenario():
        async def emit(*args, **kwargs):
            pass

        packer = ContextPacker(fake_counter, profile=PROFILE)
        with pytest.raises(PackingError) as caught:
            await assess_batches(base_sources(count=1), JudgeAgent(Broken()), packer, emit)
        error = caught.value
        assert error.code == "GEMINI_SERVICE_UNAVAILABLE"
        assert error.diagnostic["failure_stage"] == "provider"
        assert error.diagnostic["provider"] == {"http_status": 503}
        assert error.diagnostic["provider_calls"] == 1
        assert error.diagnostic["final_verdict_available"] is False
        assert error.diagnostic["unassessed_evidence_ids"]

    asyncio.run(scenario())

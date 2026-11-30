"""Ensure sync agent calls share the async workflow loop, without live SDK calls."""

import asyncio
from pathlib import Path

import pytest
from pydantic import SecretStr

from src.applications.tillegal.agents.judge.support import GenerationError


def test_judge_and_summary_share_query_loop(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import live_gemini_judge as transport
    from live_gemini_summary import LiveGeminiSummary

    loops = []

    class FakeCompletion:
        def __init__(self, *args, **kwargs):
            pass

        async def __call__(self, **kwargs):
            loops.append(asyncio.get_running_loop())
            await asyncio.sleep(0)
            return '{"fixture": true}'

    monkeypatch.setattr(transport, "GeminiStructuredCompletion", FakeCompletion)

    async def run():
        owner = asyncio.get_running_loop()
        # Represents Query's async completion before the two sync agent calls.
        await FakeCompletion()(model="fixture")
        for provider_type in (transport.LiveGeminiJudge, LiveGeminiSummary):
            provider = provider_type(SecretStr("fake-key"), "fixture", loop=owner)
            result = await asyncio.to_thread(provider.generate, [{"content": "system"}, {"content": "user"}])
            assert result == '{"fixture": true}'
        assert len(loops) == 3 and all(loop is owner for loop in loops)
        # Direct sync call on owner loop must fail instead of deadlocking.
        with pytest.raises(GenerationError) as error:
            provider.generate([{"content": "system"}, {"content": "user"}])
        assert error.value.code == "PROVIDER_SYNC_CALL_ON_OWNER_LOOP"

    asyncio.run(run())

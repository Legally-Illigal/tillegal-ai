import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from src.framework.llm.providers.gemini_adapter import GeminiProviderError
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget


@pytest.mark.parametrize('statuses,expected_calls,error', [
    ([503, 503, 200], 3, None), ([503, 503, 503], 3, 503), ([401], 1, 401),
])
def test_counter_retries_only_transients_without_generation_budget(
    tmp_path, monkeypatch, statuses, expected_calls, error
):
    post = AsyncMock(side_effect=[httpx.Response(s, json={'totalTokens': 123}) for s in statuses])
    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    sleep = AsyncMock()
    monkeypatch.setattr('src.framework.llm.providers.gemini_budgeted.asyncio.sleep', sleep)
    ledger = tmp_path/'ledger.json'
    completion = BudgetedGeminiCompletion(SecretStr('fake'), GenerationBudget(ledger))

    async def run():
        if error:
            with pytest.raises(GeminiProviderError) as caught:
                await completion.count_request({}, model='gemini-3.5-flash-lite')
            assert caught.value.http_status == error
        else:
            assert await completion.count_request({}, model='gemini-3.5-flash-lite') == 123

    asyncio.run(run())
    assert post.await_count == expected_calls
    assert not ledger.exists()
    assert [c.args[0] for c in sleep.await_args_list] == ([5, 10] if expected_calls == 3 else [])


def test_counter_network_failure_recovers(tmp_path, monkeypatch):
    post = AsyncMock(side_effect=[httpx.ConnectError('private details'), httpx.Response(200, json={'totalTokens': 8})])
    monkeypatch.setattr(httpx.AsyncClient, 'post', post)
    monkeypatch.setattr('src.framework.llm.providers.gemini_budgeted.asyncio.sleep', AsyncMock())
    completion = BudgetedGeminiCompletion(SecretStr('fake'), GenerationBudget(tmp_path/'ledger.json'))
    assert asyncio.run(completion.count_request({}, model='gemini-3.5-flash-lite')) == 8


def test_batch_counter_preserves_safe_provider_diagnostic():
    from src.applications.tillegal.agents.judge.agent import JudgeAgent
    from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingError
    from src.applications.tillegal.agents.judge.related_batches import assess_batches
    from tests.unit.applications.tillegal.test_judge_context_pack import PROFILE
    from tests.unit.applications.tillegal.test_related_judge_batches import Model, base_sources

    async def counter(*args, **kwargs):
        raise GeminiProviderError('GEMINI_TOKEN_PREFLIGHT_FAILED', 503)

    async def run():
        with pytest.raises(PackingError) as caught:
            await assess_batches(
                base_sources(count=1), JudgeAgent(Model()), ContextPacker(counter, profile=PROFILE), AsyncMock()
            )
        assert caught.value.diagnostic['failure_stage'] == 'counter'
        assert caught.value.diagnostic['http_status'] == 503
        assert caught.value.diagnostic['counter_error_code'] == 'GEMINI_TOKEN_PREFLIGHT_FAILED'
        assert caught.value.diagnostic['provider_calls'] == 0

    asyncio.run(run())

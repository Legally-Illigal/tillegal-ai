"""Preserve Query provider diagnostics without raw exceptions or live calls."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from examples.evidence_multiround_offline import fixture_rounds
from examples.orchestrator_multiround_offline import FixtureJudge, FixtureRetrieval, FixtureSummary
from src.applications.tillegal.agents.query.refine import QueryRefiner
from src.applications.tillegal.agents.query.semantic import SemanticQueryAgent
from src.framework.llm.providers.gemini_adapter import GeminiProviderError
from src.framework.runtime.execution_context import ExecutionContext
from src.multi_round_bootstrap import create_multi_round_workflow
from src.query_search_bootstrap import QuerySearch


@pytest.mark.parametrize(
    "code,status",
    [
        ("GEMINI_AUTHENTICATION_FAILED", 401),
        ("GEMINI_RATE_LIMITED", 429),
        ("GEMINI_SERVICE_UNAVAILABLE", 503),
        ("GEMINI_INVALID_REQUEST", 400),
    ],
)
def test_provider_error_survives_query_and_graph(code, status):
    async def scenario():
        plan, options, _ = fixture_rounds()
        complete = AsyncMock(side_effect=GeminiProviderError(code, status))
        retrieval = FixtureRetrieval(plan, options)
        pipeline = QuerySearch(retrieval, options, SemanticQueryAgent(complete, "fixture"))
        flow = create_multi_round_workflow(
            pipeline,
            judge_provider=FixtureJudge(),
            summary_provider=FixtureSummary(),
            refiner=QueryRefiner(AsyncMock(), "fixture"),
        )
        output = await flow.execute(plan["original"], ExecutionContext(run_id="diagnostic", request_id="diagnostic"))
        assert output.errors == ["QUERY_ANALYSIS_PROVIDER_ERROR"]
        assert output.query_diagnostics == {
            "code": "QUERY_ANALYSIS_PROVIDER_ERROR",
            "provider_code": code,
            "http_status": status,
        }
        assert not retrieval.calls and output.counters.judge_attempts == 0

    asyncio.run(scenario())

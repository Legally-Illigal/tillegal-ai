"""Native HTTP -> provider -> owner loop -> real graph retry regression, all offline."""

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA, error_result
from src.applications.tillegal.agents.response.schemas import LLM_OUTPUT_SCHEMA
from src.applications.tillegal.agents.verify.recovery_policy import propose_recovery
from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider
from src.framework.llm.providers.gemini_adapter import GeminiProviderError
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget
from src.framework.runtime.execution_context import ExecutionContext
from tests.graph.test_multi_round_workflow import setup


@pytest.fixture(autouse=True)
def opt_in_native_bridge(monkeypatch):
    # Exercise live-mode bridge with explicit opt-in; every HTTP request is MockTransport.
    from functools import partial

    import tests.graph.test_multi_round_workflow as harness
    from src.multi_round_bootstrap import create_multi_round_workflow

    monkeypatch.setattr(harness, "create_multi_round_workflow", partial(create_multi_round_workflow, allow_live=True))


def mock_http(monkeypatch, statuses, success_text):
    calls = []
    real_client = httpx.AsyncClient

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent", "countTokens"]})
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 100})
        assert request.url.path.endswith(":generateContent")
        calls.append(json.loads(request.content))
        status = statuses[min(len(calls) - 1, len(statuses) - 1)]
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "private upstream body"}})
        return httpx.Response(
            200,
            json={
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, "totalTokenCount": 110},
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": success_text(calls[-1])}]}}],
            },
        )

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    return calls


@pytest.mark.parametrize(
    "status,code",
    [
        (503, "GEMINI_SERVICE_UNAVAILABLE"),
        (429, "GEMINI_RATE_LIMITED"),
        (401, "GEMINI_HTTP_401"),
        (403, "GEMINI_HTTP_403"),
        (400, "GEMINI_HTTP_400"),
        (500, "GEMINI_HTTP_500"),
        (504, "GEMINI_HTTP_504"),
    ],
)
def test_native_mapping_preserves_status_and_ledger(monkeypatch, tmp_path, status, code):
    calls = mock_http(monkeypatch, [status], lambda _: "{}")
    budget = GenerationBudget(tmp_path / "ledger.json")
    complete = BudgetedGeminiCompletion(SecretStr("offline-secret"), budget)
    with pytest.raises(GeminiProviderError) as error:
        asyncio.run(complete(model="gemini-3.5-flash-lite", system="s", user="u", schema={"type": "object"}))
    assert error.value.code == code and error.value.http_status == status
    (row,) = budget.entries()
    assert row["error_code"] == code and row["http_status"] == status
    # Transient statuses (429/500/503 in the adapter's bounded retry policy) are
    # retried internally; non-transient statuses surface after a single call.
    assert len(calls) == (3 if status in (429, 500, 503) else 1)
    assert "private upstream body" not in budget.path.read_text()


@pytest.mark.parametrize("stage", ["judge", "summary"])
@pytest.mark.parametrize("status", [503, 429])
@pytest.mark.parametrize("outcome", ["success", "failed_retry", "no_budget"])
def test_native_transient_graph_retry(monkeypatch, tmp_path, stage, status, outcome):
    fallback = FixtureJudge(1) if stage == "judge" else FixtureSummary()

    def success_text(request):
        user = request["contents"][0]["parts"][0]["text"]
        return fallback.generate([{"role": "system", "content": ""}, {"role": "user", "content": user}])

    calls = mock_http(monkeypatch, [status, 200] if outcome == "success" else [status], success_text)
    budget = GenerationBudget(tmp_path / "ledger.json")

    async def scenario():
        complete = BudgetedGeminiCompletion(SecretStr("offline"), budget, stage=stage)
        schema = OUTPUT_SCHEMA if stage == "judge" else LLM_OUTPUT_SCHEMA
        bridge = OwnerLoopProvider(complete, "gemini-3.5-flash-lite", asyncio.get_running_loop(), schema, schema)
        config = {f"max_{stage}_retries": 0 if outcome == "no_budget" else 1, "retry_backoff_seconds": 0.0}
        configured = setup(
            judge=bridge if stage == "judge" else FixtureJudge(1),
            summary=bridge if stage == "summary" else FixtureSummary(),
            config=config,
        )
        result = await configured[0].execute(configured[1], ExecutionContext(run_id="test", request_id="test"))
        assert len(configured[2].calls) == 1
        return result

    result = asyncio.run(scenario())
    # The adapter absorbs transient statuses with bounded internal retries, so a
    # first-call 503/429 followed by success completes within one graph attempt.
    if outcome == "success":
        attempts = 1
        assert len(calls) == 2 and calls[0] == calls[1]
        assert getattr(result.counters, stage + "_attempts") == 1
        assert getattr(result.counters, stage + "_retries") == 0
        first = next(e for e in result.events if e["stage"] == stage and e["phase"] == "finished")
        assert first["output"]["telemetry"]["provider"]["http_status"] == 200
        assert result.workflow_status == "COMPLETED" and not result.errors
        assert result.summary_output is not None
    else:
        attempts = 1 if outcome == "no_budget" else 2
        assert len(calls) == 3 * attempts
        assert getattr(result.counters, stage + "_attempts") == attempts
        assert getattr(result.counters, stage + "_retries") == attempts - 1
        first = next(e for e in result.events if e["stage"] == stage and e["phase"] == "finished")
        assert first["output"]["telemetry"]["provider"]["http_status"] == status
        assert result.workflow_status == "ERROR" and result.stop_reason == stage + "_error"
    assert len(budget.entries()) == attempts
    if outcome == "failed_retry":
        with pytest.raises(GeminiProviderError, match="GEMINI_REPEATED_FAILURE_STOP"):
            budget.reserve("gemini-3.5-flash-lite", stage, 8000, 4096)
    assert result.counters.search_rounds_completed == 1


@pytest.mark.parametrize("stage", ["judge", "summary"])
@pytest.mark.parametrize("failure", ["auth", "schema", "model_error"])
def test_native_nontransport_errors_not_retried(monkeypatch, tmp_path, stage, failure):
    text = json.dumps(error_result("GEMINI_SERVICE_UNAVAILABLE")) if failure == "model_error" else "{}"
    calls = mock_http(monkeypatch, [401 if failure == "auth" else 200], lambda _: text)

    async def scenario():
        complete = BudgetedGeminiCompletion(SecretStr("offline"), GenerationBudget(tmp_path / "ledger.json"))
        schema = OUTPUT_SCHEMA if stage == "judge" else LLM_OUTPUT_SCHEMA
        bridge = OwnerLoopProvider(complete, "gemini-3.5-flash-lite", asyncio.get_running_loop(), schema, schema)
        configured = setup(
            judge=bridge if stage == "judge" else FixtureJudge(1),
            summary=bridge if stage == "summary" else FixtureSummary(),
        )
        return await configured[0].execute(configured[1], ExecutionContext(run_id="test", request_id="test"))

    result = asyncio.run(scenario())
    assert len(calls) == 1 and result.workflow_status == "ERROR"
    assert getattr(result.counters, stage + "_retries") == 0


@pytest.mark.parametrize(
    "code", ["GEMINI_SERVICE_UNAVAILABLE", "GEMINI_RATE_LIMITED", "GEMINI_HTTP_503", "GEMINI_HTTP_429"]
)
def test_verify_policy_accepts_canonical_and_legacy_codes(code):
    report = {"errors": [{"code": code}], "claim_reports": []}
    assert propose_recovery(report).action == "RETRY_VERIFY"

"""Mock HTTP transport proves count/generation use identical native request bodies."""

import asyncio
import json

import httpx
from pydantic import SecretStr

from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
from src.applications.tillegal.runtime_profile import wire_schema
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget, build_request


def test_real_provider_builder_count_and_generate_share_representation(monkeypatch, tmp_path):
    calls = []

    def handle(request):
        body = json.loads(request.content) if request.content else None
        calls.append((request.url.path, body))
        if request.method == "GET":
            return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 100})
        return httpx.Response(
            200,
            json={
                "modelVersion": "gemini-3.5-flash-lite",
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 2, "totalTokenCount": 102},
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}],
            },
        )

    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle)

    def client(**kwargs):
        kwargs["transport"] = transport
        return real_client(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)

    async def scenario():
        complete = BudgetedGeminiCompletion(SecretStr("fixture-only"), GenerationBudget(tmp_path / "ledger.json"))
        body = build_request(system="s", user="u", schema=OUTPUT_SCHEMA, max_output_tokens=2048)
        assert complete.build_request(system="s", user="u", schema=wire_schema(OUTPUT_SCHEMA)) == body
        assert await complete.count_request(body, model="gemini-3.5-flash-lite") == 100
        assert await complete.generate_request(model="gemini-3.5-flash-lite", request=body) == "{}"
        counts = [b["generateContentRequest"] for path, b in calls if path.endswith(":countTokens")]
        generation = [b for path, b in calls if path.endswith(":generateContent")]
        assert len(counts) == 2 and len(generation) == 1
        for counted in counts:
            assert counted == {"model": "models/gemini-3.5-flash-lite", **generation[0]}
        assert generation[0] == body

    asyncio.run(scenario())

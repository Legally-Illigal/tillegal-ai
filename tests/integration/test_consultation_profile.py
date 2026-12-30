"""API uses the shared profile and existing history service, with no live I/O."""

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.api.dependencies import require_service_token
from src.api.schemas.chat import ConsultationRequest
from src.application.services.chat_service import ChatService, ConsultationBusyError
from src.applications.tillegal.conversation import ContextResolver, ConversationService
from src.bootstrap import create_app as build_app
from src.core.config import AppSettings


def create_app(*args, **kwargs):
    # Existing offline integration fixtures inject dependencies; no auth bypass exists in production.
    app = build_app(*args, **kwargs)
    app.dependency_overrides[require_service_token] = lambda: None
    return app


def fixture_factory(captured):
    from examples.orchestrator_verify_offline import fixture_verified_workflow

    async def resolve(**kwargs):
        import json

        payload = json.loads(kwargs["user"])
        captured.append(payload)
        return json.dumps(
            {
                "status": "READY",
                "resolved_question": payload["history"][0]["content"],
                "clarification": None,
                "history_used": True,
                "used_history_turns": [0],
                "reason_code": "CONTEXT_RESOLVED",
            }
        )

    def factory(profile, day, run_id):
        from src.applications.tillegal.runtime_profile import graph_config

        workflow, question, *_ = fixture_verified_workflow(config=graph_config(profile))
        captured.append((profile, day, run_id, question))
        return ConversationService(workflow, resolver=ContextResolver(resolve, "fixture/history"))

    return factory


@pytest.mark.parametrize("mode", ["single_agent", "multi_agent"])
def test_modes_and_existing_history_policy(mode):
    captured = []
    app = create_app(AppSettings(), chat_factory=fixture_factory(captured))
    with TestClient(app) as client:
        # The legal fixture requires its synthetic question. A follow-up resolves to it.
        from examples.evidence_multiround_offline import fixture_rounds

        question = fixture_rounds()[0]["original"]
        response = client.post(
            "/consultation",
            json={
                "prompt": "Thế trường hợp đó?",
                "workflow_mode": mode,
                "as_of_date": "2026-11-30",
                "history": [{"role": "user", "content": question}],
            },
            headers={"X-Request-ID": "api-test"},
        )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["history_used"] is True and result["used_history_turns"] == [0]
    assert result["request_id"] == "api-test" and result["verification_status"] == "COMPLETE"
    profile, day, run_id, _ = captured[0]
    if mode == "single_agent":
        # Regular users take the fast lean pipeline.
        assert profile.profile == "lean" and profile.max_search_rounds == 1 and not profile.verify_enabled
    else:
        assert profile.top_k == 5 and profile.max_search_rounds == 5 and profile.repair_enabled
    assert day == date(2026, 11, 30)
    assert "carrier" not in result and "budget" not in result


@pytest.mark.parametrize("field", ["api_key", "provider", "live_enabled", "top_k", "timeout_seconds", "output_root"])
def test_client_cannot_change_runtime(field):
    def forbidden(*args):
        pytest.fail("must not build workflow")

    with TestClient(create_app(AppSettings(), chat_factory=forbidden)) as client:
        response = client.post("/consultation", json={"prompt": "test", field: "injected"})
    assert response.status_code == 422


def test_live_disabled_does_not_fallback_to_fixture():
    with TestClient(create_app(AppSettings())) as client:
        response = client.post("/consultation", json={"prompt": "test"})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "QA_SERVICE_UNAVAILABLE"


def test_inflight_cancel_cleanup_and_shutdown():
    async def execute():
        gate = asyncio.Event()
        started = asyncio.Event()
        received = []

        class Waiting:
            async def execute(self, prompt, context, **kwargs):
                received.append((prompt, context.run_id, context.request_id, kwargs["timeout_seconds"]))
                started.set()
                await gate.wait()

        service = ChatService(AppSettings(orchestrator={"max_inflight": 1}), factory=lambda *args: Waiting())
        task = asyncio.create_task(service.consult(ConsultationRequest(prompt="first"), "req1"))
        await started.wait()
        with pytest.raises(ConsultationBusyError):
            await service.consult(ConsultationRequest(prompt="second"), "req2")
        assert len(received) == 1 and received[0][-1] == 240
        await service.close()
        assert task.cancelled() and service.inflight == 0 and not service.tasks

    asyncio.run(execute())


def test_two_requests_no_state_or_run_id_leak():
    async def execute():
        contexts = []
        gate = asyncio.Event()

        class FixtureService:
            async def execute(self, prompt, context, **kwargs):
                contexts.append((prompt, context))
                if len(contexts) == 2:
                    gate.set()
                await gate.wait()
                return SimpleNamespace(
                    workflow_output=None,
                    resolution=SimpleNamespace(
                        clarification=prompt,
                        history_used=False,
                        used_history_turns=[],
                        reason_code="AMBIGUOUS_REFERENCE",
                    ),
                    request_id=context.request_id,
                    run_id=context.run_id,
                    workflow_status="CLARIFICATION_REQUIRED",
                )

        service = ChatService(AppSettings(), factory=lambda *args: FixtureService())
        outputs = await asyncio.gather(
            *(service.consult(ConsultationRequest(prompt=f"prompt-{i}"), f"req-{i}") for i in range(2))
        )
        assert [o.content for o in outputs] == ["prompt-0", "prompt-1"]
        assert len({o.run_id for o in outputs}) == 2
        assert len({id(c.cancellation_token) for _, c in contexts}) == 2
        assert service.inflight == 0

    asyncio.run(execute())


def test_lifespan_reuses_and_closes_retrieval_transport(monkeypatch):
    events = []

    class Transport:
        def aclose(self):
            events.append("transport_closed")

    client = SimpleNamespace(postgrest=Transport())
    monkeypatch.setattr("src.bootstrap.create_supabase_client", lambda *args: client)

    def retrieval(*args, **kwargs):
        events.append("retrieval_built")
        return SimpleNamespace()

    # bootstrap builds the service via src.retrieval_bootstrap, which binds the
    # name at import time — patch where it is actually looked up.
    monkeypatch.setattr("src.retrieval_bootstrap.RetrievalService", retrieval)
    settings = AppSettings(
        orchestrator={"live_enabled": True},
        supabase={"url": "https://fixture.example", "service_role_key": "fixture-key"},
    )
    app = create_app(settings)
    with TestClient(app) as api:
        assert api.get("/health/live").status_code == 200
        assert app.state.chat_service.retrieval_service is not None
    assert events == ["retrieval_built", "transport_closed"]
    assert app.state.chat_service.closed


def test_timeout_is_safe_http_error():
    class TimedOut:
        async def execute(self, *args, **kwargs):
            raise TimeoutError("provider body must not appear")

    with TestClient(create_app(AppSettings(), chat_factory=lambda *args: TimedOut())) as client:
        response = client.post("/consultation", json={"prompt": "fixture"})
    assert response.status_code == 504
    assert "provider body" not in response.text


def test_no_history_bypass_metadata():
    captured = []
    from examples.evidence_multiround_offline import fixture_rounds

    question = fixture_rounds()[0]["original"]
    with TestClient(create_app(AppSettings(), chat_factory=fixture_factory(captured))) as client:
        response = client.post("/consultation", json={"prompt": question, "history": []})
    assert response.status_code == 200
    assert response.json()["history_used"] is False
    assert response.json()["used_history_turns"] == []
    assert len(captured) == 1

"""Backend contract, service auth and technical error envelopes without live I/O."""

import asyncio
import json
import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.application.dto.chat import CitationResponse, ConsultationResponse
from src.application.services.consultation_errors import failure_for_codes
from src.applications.tillegal.conversation import ContextResolutionError, ConversationService
from src.bootstrap import create_app
from src.core.config import AppSettings, load_settings

TOKEN = "fixture-service-token-not-a-real-secret"
HEADERS = {"X-AI-Service-Token": TOKEN, "X-Request-ID": "contract-request"}


def app_for(factory=None, *, token=TOKEN):
    return create_app(AppSettings(security={"consultation_service_token": token}), chat_factory=factory)


def fixture_service(*, verifier=None, summary_provider=None, judge=None, abstain=False):
    from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
    from examples.orchestrator_verify_offline import fixture_verified_workflow

    class Abstain(FixtureSummary):
        def generate(self, messages):
            return json.dumps({"units": [], "limitations": ["Fixture cannot conclude"], "abstain": True})

    def factory(*args):
        workflow, _, *_ = fixture_verified_workflow(
            judge=judge or FixtureJudge(1),
            verify_agent=verifier,
            summary_provider=Abstain() if abstain else summary_provider,
        )
        return ConversationService(workflow)

    return factory


def question():
    from examples.evidence_multiround_offline import fixture_rounds

    return fixture_rounds()[0]["original"]


@pytest.mark.parametrize("credential,status", [(None, 401), ("wrong", 401), (TOKEN, 200)])
def test_service_auth(credential, status):
    headers = {"X-Request-ID": "auth-test"}
    if credential:
        headers["X-AI-Service-Token"] = credential
    with TestClient(app_for(fixture_service())) as client:
        result = client.post("/consultation", json={"prompt": question()}, headers=headers)
        assert client.get("/health/live").status_code == 200
    assert result.status_code == status
    assert result.headers["X-Request-ID"] == result.json()["request_id"] == "auth-test"
    assert TOKEN not in result.text
    if status == 401:
        assert result.json()["run_id"] is None
        assert result.json()["partial_result"] is None


def test_missing_server_credential_never_authorizes_even_fixture():
    def forbidden(*args):
        pytest.fail("not authorized")

    with TestClient(app_for(forbidden, token=None)) as client:
        result = client.post("/consultation", json={"prompt": "fixture"}, headers=HEADERS)
    assert result.status_code == 503
    assert result.json()["error"]["code"] == "QA_SERVICE_UNAVAILABLE"


def test_secret_config_and_yaml_env_override(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text("{}", encoding="utf-8")
    settings = load_settings(path, environ={"AI_SERVICE_TOKEN": TOKEN})
    assert TOKEN not in repr(settings)
    assert TOKEN not in settings.model_dump_json()
    with pytest.raises(ValueError):
        load_settings(path, environ={"AI_SERVICE_TOKEN": " "})


def test_success_typed_citation_and_verdict(caplog):
    with (
        TestClient(app_for(fixture_service())) as client,
        caplog.at_level(logging.INFO, logger="tillegal.observability"),
    ):
        result = client.post("/consultation", json={"prompt": question()}, headers=HEADERS)
    assert result.status_code == 200
    body = result.json()
    assert body["schema_version"] == "consultation-v1"
    assert body["workflow_status"] == "COMPLETED" and body["verification_status"] == "COMPLETE"
    assert body["verification_overall_status"] == "UNVERIFIED"
    assert body["history_used"] is False
    citation = body["citations"][0]
    assert citation["id"] == "R1" and citation["validityStatus"] == "unknown"
    assert set(citation) == {
        "id",
        "index",
        "documentTitle",
        "articleReference",
        "sourceUrl",
        "citedText",
        "validityStatus",
        "evidenceScope",
    }
    events = [r.event_data for r in caplog.records if hasattr(r, "event_data")]
    assert events and all(e["request_id"] == body["request_id"] for e in events)


def test_optional_citation_values_remain_null():
    result = CitationResponse(id="R1", index=1).model_dump(mode="json", by_alias=True)
    assert result["documentTitle"] is None and result["sourceUrl"] is None
    assert result["validityStatus"] == "unknown"
    with pytest.raises(ValidationError):
        CitationResponse(id="R1", index=1, validityStatus="verified")


def test_abstain_and_insufficient_are_business_results():
    from examples.orchestrator_multiround_offline import FixtureJudge

    with TestClient(app_for(fixture_service(abstain=True, judge=FixtureJudge(99)))) as client:
        result = client.post("/consultation", json={"prompt": question()}, headers=HEADERS)
    assert result.status_code == 200
    assert result.json()["citations"] == []
    assert result.json()["verification_status"] == "SKIPPED"


def test_invalid_legal_verdict_is_not_an_http_failure():
    from examples.orchestrator_verify_offline import FixtureVerifier
    from src.applications.tillegal.agents.verify.agent import VerifyAgent
    from src.applications.tillegal.agents.verify.context import ContextBuilder

    class WrongSource:
        def resolve(self, citations):
            return {c["citation_id"]: {"state": "WRONG_SOURCE"} for c in citations}

    agent = VerifyAgent(FixtureVerifier(), context_builder=ContextBuilder(WrongSource()), mode="fixture")
    with TestClient(app_for(fixture_service(verifier=agent))) as client:
        result = client.post("/consultation", json={"prompt": question()}, headers=HEADERS)
    assert result.status_code == 200
    assert result.json()["verification_overall_status"] == "INVALID"
    assert result.json()["verification_status"] == "COMPLETE"


def test_verify_partial_provider_503_is_not_success(caplog):
    from examples.orchestrator_verify_offline import FixtureVerifier
    from src.applications.tillegal.agents.verify.agent import VerifyAgent
    from src.applications.tillegal.agents.verify.contracts import VerifyError

    class Unavailable(FixtureVerifier):
        def assess(self, *args):
            raise VerifyError("GEMINI_HTTP_503")

    with TestClient(app_for(fixture_service(verifier=VerifyAgent(Unavailable(), mode="fixture")))) as client:
        with caplog.at_level(logging.INFO, logger="tillegal.observability"):
            result = client.post("/consultation", json={"prompt": question()}, headers=HEADERS)
    assert result.status_code == 503
    body = result.json()
    assert body["error"]["code"] == "QA_PROVIDER_UNAVAILABLE" and body["error"]["retryable"]
    assert body["run_id"].startswith("consult-") and body["partial_result"] is None
    assert "content" not in body and "carrier" not in result.text
    assert result.headers["Retry-After"] == "1"
    event = next(
        r.event_data for r in caplog.records if getattr(r, "event_data", {}).get("event") == "consultation_failed"
    )
    assert event["run_id"] == body["run_id"] and event["code"] == body["error"]["code"]


def test_bad_summary_reference_is_salvaged():
    from examples.orchestrator_multiround_offline import FixtureSummary

    class Bad(FixtureSummary):
        def generate(self, messages):
            result = json.loads(super().generate(messages))
            result["units"][0]["evidence_ids"] = ["FOREIGN_REFERENCE"]
            return json.dumps(result)

    with TestClient(app_for(fixture_service(summary_provider=Bad()))) as client:
        response = client.post("/consultation", json={"prompt": question()}, headers=HEADERS)
    # The invalid unit is dropped deterministically (never published) instead of
    # failing the whole run as an upstream error.
    assert response.status_code == 200
    assert "FOREIGN_REFERENCE" not in response.text


@pytest.mark.parametrize(
    "error,status,code",
    [
        (TimeoutError("raw provider body"), 504, "QA_TIMEOUT"),
        (ContextResolutionError("CONTEXT_PROVIDER_TIMEOUT"), 504, "QA_TIMEOUT"),
        (ContextResolutionError("CONTEXT_PROVIDER_ERROR"), 503, "QA_PROVIDER_UNAVAILABLE"),
        (ContextResolutionError("CONTEXT_INPUT_INVALID"), 422, "QA_INVALID_REQUEST"),
        (ContextResolutionError("CONTEXT_OUTPUT_INVALID"), 502, "QA_UPSTREAM_INVALID_OUTPUT"),
        (RuntimeError("raw provider body /private/key"), 500, "QA_INTERNAL_ERROR"),
    ],
)
def test_exception_policy_safe_envelope(error, status, code):
    class Failed:
        async def execute(self, *args, **kwargs):
            raise error

    with TestClient(app_for(lambda *args: Failed())) as client:
        response = client.post("/consultation", json={"prompt": "fixture"}, headers=HEADERS)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["run_id"].startswith("consult-")
    assert "raw provider" not in response.text and "/private/key" not in response.text


def test_config_failed_before_provider_is_503():
    def fail(*args):
        raise ValueError("credentials must not leak")

    with TestClient(app_for(fail)) as client:
        response = client.post("/consultation", json={"prompt": "fixture"}, headers=HEADERS)
    assert response.status_code == 503 and "credentials" not in response.text


@pytest.mark.parametrize(
    "body",
    [
        {"prompt": ""},
        {"prompt": "x", "api_key": "do-not-echo"},
        {"prompt": "x", "history": [{"role": "system", "content": "do-not-echo"}]},
    ],
)
def test_validation_does_not_echo_rejected_inputs(body):
    with TestClient(app_for(fixture_service())) as client:
        response = client.post("/consultation", json=body, headers=HEADERS)
    assert response.status_code == 422
    assert response.json()["run_id"] is None
    assert response.json()["error"]["code"] == "QA_INVALID_REQUEST"
    assert "do-not-echo" not in response.text


def test_openapi_models_and_examples_are_explicit():
    with TestClient(app_for(fixture_service())) as client:
        schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/consultation"]["post"]
    assert set(operation["responses"]) >= {"200", "401", "422", "500", "502", "503", "504"}
    assert (
        operation["security"]
        and schema["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-AI-Service-Token"
    )
    models = schema["components"]["schemas"]
    assert models["ConsultationResponse"]["properties"]["workflow_status"]["enum"] == [
        "COMPLETED",
        "CLARIFICATION_REQUIRED",
    ]
    assert models["CitationResponse"]["properties"]["validityStatus"]["enum"] == [
        "active",
        "expired",
        "amended",
        "unknown",
    ]
    for status in ("200", "503", "504"):
        assert operation["responses"][status]["content"]["application/json"].get("examples") or operation["responses"][
            status
        ]["content"]["application/json"].get("example")
    with pytest.raises(ValidationError):
        example = operation["responses"]["200"]["content"]["application/json"]["examples"]["completed"]["value"]
        ConsultationResponse.model_validate({**example, "workflow_status": "ERROR"})


@pytest.mark.parametrize(
    "codes,status",
    [
        (["VERIFY_PARTIAL", "GEMINI_HTTP_503", "VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS"], 503),
        (["PROVIDER_TIMEOUT"], 504),
        (["INVALID_OUTPUT_REFERENCE"], 502),
        (["VERIFY_BUDGET_EXHAUSTED"], 503),
        (["UNRECOGNIZED_FAILURE"], 500),
    ],
)
def test_current_error_codes_are_mapped_without_message_matching(codes, status):
    assert failure_for_codes(codes).status == status


def test_clarification_does_not_run_legal_workflow():
    from src.applications.tillegal.conversation import ContextResolver

    class Never:
        async def execute(self, *args, **kwargs):
            pytest.fail("clarification must not execute legal workflow")

    async def resolve(**kwargs):
        return json.dumps(
            {
                "status": "CLARIFICATION_REQUIRED",
                "resolved_question": None,
                "clarification": "Bạn đang nói tới trường hợp nào?",
                "history_used": True,
                "used_history_turns": [0],
                "reason_code": "AMBIGUOUS_REFERENCE",
            }
        )

    def factory(*args):
        return ConversationService(Never(), resolver=ContextResolver(resolve, "fixture/context"))

    with TestClient(app_for(factory)) as client:
        response = client.post(
            "/consultation",
            json={"prompt": "Trường hợp đó?", "history": [{"role": "user", "content": "Một trường hợp chưa đủ rõ"}]},
            headers=HEADERS,
        )
    assert response.status_code == 200
    assert response.json()["workflow_status"] == "CLARIFICATION_REQUIRED"
    assert response.json()["verification_status"] == "NOT_RUN"
    assert response.json()["history_used"] is True


def test_whole_conversation_deadline_returns_504():
    class WaitingLegal:
        async def execute(self, *args, **kwargs):
            await asyncio.Event().wait()

    app = create_app(
        AppSettings(orchestrator={"timeout_seconds": 0.05}, security={"consultation_service_token": TOKEN}),
        chat_factory=lambda *args: ConversationService(WaitingLegal()),
    )
    with TestClient(app) as client:
        response = client.post("/consultation", json={"prompt": "fixture"}, headers=HEADERS)
    assert response.status_code == 504
    assert response.json()["run_id"].startswith("consult-")


def test_busy_http_envelope_and_retry_after():
    import httpx

    async def execute():
        started, release = asyncio.Event(), asyncio.Event()

        class WaitingLegal:
            async def execute(self, *args, **kwargs):
                started.set()
                await release.wait()
                raise TimeoutError()

        app = create_app(
            AppSettings(orchestrator={"max_inflight": 1}, security={"consultation_service_token": TOKEN}),
            chat_factory=lambda *args: ConversationService(WaitingLegal()),
        )
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
                first = asyncio.create_task(client.post("/consultation", json={"prompt": "first"}, headers=HEADERS))
                await started.wait()
                second = await client.post("/consultation", json={"prompt": "second"}, headers=HEADERS)
                assert second.status_code == 503 and second.headers["Retry-After"] == "1"
                assert second.json()["error"]["code"] == "QA_SERVICE_BUSY"
                assert second.json()["run_id"] is None
                release.set()
                assert (await first).status_code == 504
                assert app.state.chat_service.inflight == 0

    asyncio.run(execute())


def test_disconnected_request_cancels_service(monkeypatch):
    import httpx
    from starlette.requests import Request

    async def disconnected(self):
        await asyncio.sleep(0.02)
        return True

    monkeypatch.setattr(Request, "is_disconnected", disconnected)

    async def execute():
        cancelled = asyncio.Event()

        class Waiting:
            async def execute(self, *args, **kwargs):
                try:
                    await asyncio.Event().wait()
                finally:
                    cancelled.set()

        app = app_for(lambda *args: ConversationService(Waiting()))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
                with pytest.raises(asyncio.CancelledError):
                    await client.post("/consultation", json={"prompt": "fixture"}, headers=HEADERS)
                assert cancelled.is_set() and app.state.chat_service.inflight == 0

    asyncio.run(execute())


@pytest.mark.parametrize(
    "code,status",
    [
        ("RETRIEVAL_TIMEOUT", 504),
        ("DATABASE_READ_FAILED", 503),
        ("INVALID_REPOSITORY_RESPONSE", 502),
        ("INDEX_NOT_READY", 503),
    ],
)
def test_retrieval_technical_codes(code, status):
    assert failure_for_codes([code]).status == status


def test_success_dto_rejects_technical_verify_errors():
    example = {
        "content": "draft",
        "request_id": "r",
        "run_id": "run",
        "as_of_date": "2026-11-30",
        "workflow_status": "COMPLETED",
        "history_used": False,
        "used_history_turns": [],
        "verification_status": "PARTIAL",
    }
    with pytest.raises(ValidationError):
        ConsultationResponse.model_validate(example)


def test_success_dto_accepts_soft_partial_verify():
    """Soft-partial verify (budget/deadline/scan-cap) completes with a usable draft."""
    example = {
        "content": "draft",
        "request_id": "r",
        "run_id": "run",
        "as_of_date": "2026-11-30",
        "workflow_status": "COMPLETED",
        "history_used": False,
        "used_history_turns": [],
        "verification_status": "PARTIAL",
        "verification_soft_partial": True,
        "stop_reason": "search_budget_exhausted",
    }
    response = ConsultationResponse.model_validate(example)
    assert response.verification_soft_partial is True
    # ERROR (kỹ thuật thật) vẫn bị chặn dù gắn cờ soft-partial
    with pytest.raises(ValidationError):
        ConsultationResponse.model_validate({**example, "verification_status": "ERROR"})


@pytest.mark.parametrize("code", ["GEMINI_HTTP_408", "GEMINI_HTTP_504"])
def test_upstream_timeout_statuses_are_504(code):
    assert failure_for_codes([code]).status == 504

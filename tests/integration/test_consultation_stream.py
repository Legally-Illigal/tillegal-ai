"""SSE consultation stream contract without live I/O."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from src.core.config import AppSettings
from tests.integration.test_consultation_contract import HEADERS, TOKEN, app_for, fixture_service, question


def parse_sse(text):
    events = []
    for frame in text.split("\n\n"):
        frame = frame.strip()
        if not frame:
            continue
        event = "message"
        data_lines = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())
        assert data_lines, f"SSE frame without data: {frame!r}"
        events.append((event, json.loads("\n".join(data_lines))))
    return events


def test_stream_success_event_sequence():
    with TestClient(app_for(fixture_service())) as client:
        response = client.post("/consultation/stream", json={"prompt": question()}, headers=HEADERS)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "meta"
    assert names[-1] == "done"
    assert "error" not in names
    meta = events[0][1]
    assert meta["run_id"].startswith("consult-")
    assert meta["workflow_mode"] == "single_agent"
    statuses = [payload for name, payload in events if name == "status"]
    assert statuses, "expected at least one status event"
    assert all(set(payload) >= {"stage", "label", "at"} for payload in statuses)
    citations = [payload for name, payload in events if name == "citations"]
    assert len(citations) == 1
    done = events[-1][1]
    assert done["schema_version"] == "consultation-v1"
    assert done["content"]
    assert done["request_id"] == "contract-request"
    assert done["run_id"] == meta["run_id"]
    assert citations[0]["citations"] == done["citations"]
    # Citation aliases stay BE-compatible (camelCase) inside the stream payload.
    for citation in done["citations"]:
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


def test_stream_requires_service_token():
    with TestClient(app_for(fixture_service())) as client:
        response = client.post("/consultation/stream", json={"prompt": question()})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "QA_SERVICE_UNAUTHORIZED"


def test_stream_error_event_instead_of_http_error():
    class Failed:
        async def execute(self, *args, **kwargs):

            raise TimeoutError()

    with TestClient(app_for(lambda *args: Failed())) as client:
        response = client.post("/consultation/stream", json={"prompt": "fixture"}, headers=HEADERS)
    assert response.status_code == 200
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "meta"
    assert names[-1] == "error"
    assert "done" not in names
    error = events[-1][1]
    assert error["schema_version"] == "consultation-error-v1"
    assert error["error"]["code"] == "QA_TIMEOUT"
    assert error["run_id"].startswith("consult-")


def test_stream_service_busy_yields_error_event():
    calls = {"count": 0}

    def factory(*args):
        calls["count"] += 1
        raise AssertionError("busy stream must not build a service")

    async def scenario():
        from src.api.schemas.chat import ConsultationRequest
        from src.application.services.chat_service import ChatService

        service = ChatService(
            AppSettings(orchestrator={"max_inflight": 1}, security={"consultation_service_token": TOKEN}),
            factory=factory,
        )
        service.inflight = 1  # admission must reject without building a workflow
        events = [item async for item in service.consult_stream(ConsultationRequest(prompt="fixture"), "req-1")]
        return events

    events = asyncio.run(scenario())
    assert [name for name, _ in events] == ["error"]
    assert events[0][1]["error"]["code"] == "QA_SERVICE_BUSY"
    assert calls["count"] == 0


def test_stream_clarification_has_no_citations():
    from src.applications.tillegal.conversation import ContextResolver, ConversationService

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
        class Never:
            async def execute(self, *args, **kwargs):
                pytest.fail("clarification must not execute legal workflow")

        return ConversationService(Never(), resolver=ContextResolver(resolve, "fixture/context"))

    with TestClient(app_for(factory)) as client:
        response = client.post(
            "/consultation/stream",
            json={"prompt": "Trường hợp đó?", "history": [{"role": "user", "content": "Một trường hợp chưa đủ rõ"}]},
            headers=HEADERS,
        )
    assert response.status_code == 200
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert "citations" in names
    done = events[-1][1]
    assert done["workflow_status"] == "CLARIFICATION_REQUIRED"
    assert done["citations"] == []
    assert [p for n, p in events if n == "status"] == []


def test_answer_basis_layout_keeps_http_and_stream_citation_contract():
    with TestClient(app_for(fixture_service())) as client:
        normal = client.post("/consultation", json={"prompt": question()}, headers=HEADERS)
        stream = client.post("/consultation/stream", json={"prompt": question()}, headers=HEADERS)
    assert normal.status_code == stream.status_code == 200
    events = parse_sse(stream.text)
    done = next(payload for event, payload in events if event == "done")
    for result in (normal.json(), done):
        assert "Câu trả lời\n" in result["content"]
        assert "\nNguồn tham khảo\n" in result["content"]
        assert "\nKết quả kiểm chứng\n" in result["content"]
        assert "Trích đoạn nguồn được cung cấp:" not in result["content"]
        for citation in result["citations"]:
            assert f"[{citation['id']}]" in result["content"]
            if citation["sourceUrl"]:
                assert citation["sourceUrl"] in result["content"]
            assert "sourceUrl" in citation and "citedText" in citation and "articleReference" in citation
    assert next(payload for event, payload in events if event == "citations")["citations"] == done["citations"]

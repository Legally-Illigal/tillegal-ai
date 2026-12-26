"""Internal consultation API. Workflow and history decisions remain unchanged."""

import asyncio
import json
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from src.api.dependencies import get_chat_service, require_service_token
from src.api.question_log import (
    log_consultation_error,
    log_consultation_request,
    log_consultation_response,
)
from src.api.schemas.chat import ConsultationRequest, ConsultationResponse
from src.application.dto.chat import ConsultationErrorResponse
from src.application.services.consultation_errors import INTERNAL, ConsultationExecutionError

router = APIRouter(tags=["chat"])
ERROR_RESPONSES = {
    status: {"model": ConsultationErrorResponse, "description": description}
    for status, description in (
        (401, "Service credential missing or invalid"),
        (422, "Invalid request/history"),
        (500, "Unexpected internal failure"),
        (502, "Upstream data or execution failure"),
        (503, "Disabled/unavailable/busy service"),
        (504, "Workflow/provider deadline"),
    )
}


SUCCESS_EXAMPLES = {
    "completed": {
        "summary": "Draft and verification are separate",
        "value": {
            "schema_version": "consultation-v1",
            "content": "Nội dung trả lời có căn cứ.",
            "citations": [],
            "request_id": "request-example",
            "run_id": "consult-example",
            "as_of_date": "2026-11-30",
            "workflow_status": "COMPLETED",
            "history_used": False,
            "used_history_turns": [],
            "verification_status": "COMPLETE",
            "verification_overall_status": "UNVERIFIED",
            "stop_reason": "judge_sufficient",
        },
    },
    "clarification": {
        "summary": "No legal workflow executed",
        "value": {
            "schema_version": "consultation-v1",
            "content": "Bạn muốn hỏi về trường hợp nào?",
            "citations": [],
            "request_id": "request-example",
            "run_id": "consult-example",
            "as_of_date": "2026-11-30",
            "workflow_status": "CLARIFICATION_REQUIRED",
            "history_used": False,
            "used_history_turns": [],
            "verification_status": "NOT_RUN",
            "verification_overall_status": None,
            "stop_reason": "AMBIGUOUS_REFERENCE",
        },
    },
}
SUCCESS_EXAMPLES["abstained"] = {
    "summary": "Valid abstention, not an infrastructure failure",
    "value": {
        **SUCCESS_EXAMPLES["completed"]["value"],
        "content": "Chưa đủ căn cứ để đưa ra kết luận.",
        "citations": [],
        "verification_status": "SKIPPED",
        "verification_overall_status": None,
        "stop_reason": "search_budget_exhausted",
    },
}
for status, response in ERROR_RESPONSES.items():
    response["content"] = {
        "application/json": {
            "example": {
                "schema_version": "consultation-error-v1",
                "request_id": "request-example",
                "run_id": None,
                "error": {
                    "code": {
                        401: "QA_SERVICE_UNAUTHORIZED",
                        422: "QA_INVALID_REQUEST",
                        500: "QA_INTERNAL_ERROR",
                        502: "QA_UPSTREAM_INVALID_OUTPUT",
                        503: "QA_PROVIDER_UNAVAILABLE",
                        504: "QA_TIMEOUT",
                    }[status],
                    "message": "Không thể hoàn tất yêu cầu.",
                    "retryable": status in {503, 504},
                },
                "partial_result": None,
            }
        }
    }
ERROR_RESPONSES[200] = {
    "description": "Business outcome; legal verdict does not equal execution status",
    "content": {"application/json": {"examples": SUCCESS_EXAMPLES}},
}


async def _run_consultation(service, body, request, profile_override=None):
    log_consultation_request(request.url.path, request.state.request_id, body)
    started = time.monotonic()
    task = asyncio.create_task(service.consult(body, request.state.request_id, profile_override))

    async def watch_disconnect():
        while not task.done():
            if await request.is_disconnected():
                task.cancel()
                return
            await asyncio.sleep(0.1)

    watcher = asyncio.create_task(watch_disconnect())
    try:
        result = await task
        request.state.consultation_run_id = result.run_id
        log_consultation_response(request.url.path, request.state.request_id, result, time.monotonic() - started)
        return result
    except ConsultationExecutionError as exc:
        failure = exc.failure
        log_consultation_error(request.url.path, request.state.request_id, failure.code, failure.message)
        raise
    except asyncio.CancelledError:
        log_consultation_error(request.url.path, request.state.request_id, "CLIENT_DISCONNECTED", "Client disconnected")
        task.cancel()
        raise
    except Exception:
        log_consultation_error(request.url.path, request.state.request_id, INTERNAL.code, INTERNAL.message)
        raise ConsultationExecutionError(INTERNAL) from None
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


@router.post(
    "/consultation",
    response_model=ConsultationResponse,
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_service_token)],
    summary="Consult legal workflow (internal BE-to-AI)",
)
async def consult(body: ConsultationRequest, request: Request, service=Depends(get_chat_service)):
    return await _run_consultation(service, body, request)


@router.post(
    "/consultation/lean",
    response_model=ConsultationResponse,
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_service_token)],
    summary="Consult legal workflow with the lean 3-call pipeline "
    "(single search round, no LLM verify/repair; ~3 LLM calls per turn)",
)
async def consult_lean(body: ConsultationRequest, request: Request, service=Depends(get_chat_service)):
    return await _run_consultation(service, body, request, profile_override="lean")


def _format_sse(event: str, payload) -> str:
    data = json.dumps(payload, ensure_ascii=False)
    return f"event: {event}\ndata: {data}\n\n"


@router.post(
    "/consultation/stream",
    responses=ERROR_RESPONSES,
    dependencies=[Depends(require_service_token)],
    summary="Consult legal workflow over Server-Sent Events (internal BE-to-AI). "
    "Events: meta, status, citations, done, error; the stream closes after done or error.",
)
async def consult_stream(body: ConsultationRequest, request: Request, service=Depends(get_chat_service)):
    log_consultation_request(request.url.path, request.state.request_id, body)
    started = time.monotonic()

    async def event_source():
        try:
            async for event, payload in service.consult_stream(body, request.state.request_id):
                if event == "done":
                    log_consultation_response(
                        request.url.path, request.state.request_id, payload, time.monotonic() - started
                    )
                elif event == "error":
                    failure = payload.get("error", {}) if isinstance(payload, dict) else {}
                    log_consultation_error(
                        request.url.path,
                        request.state.request_id,
                        str(failure.get("code", "UNKNOWN")),
                        str(failure.get("message", "")),
                    )
                yield _format_sse(event, payload)
        except ConsultationExecutionError as exc:
            failure = exc.failure
            log_consultation_error(
                request.url.path, request.state.request_id, failure.code, failure.message
            )
            yield _format_sse(
                "error",
                {
                    "schema_version": "consultation-error-v1",
                    "request_id": request.state.request_id,
                    "run_id": exc.run_id,
                    "error": {
                        "code": failure.code,
                        "message": failure.message,
                        "retryable": failure.retryable,
                    },
                    "partial_result": None,
                },
            )
        except Exception:
            log_consultation_error(request.url.path, request.state.request_id, INTERNAL.code, INTERNAL.message)
            yield _format_sse(
                "error",
                {
                    "schema_version": "consultation-error-v1",
                    "request_id": request.state.request_id,
                    "run_id": None,
                    "error": {
                        "code": INTERNAL.code,
                        "message": INTERNAL.message,
                        "retryable": INTERNAL.retryable,
                    },
                    "partial_result": None,
                },
            )

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

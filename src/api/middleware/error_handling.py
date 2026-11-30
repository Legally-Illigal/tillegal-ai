"""Consultation-only safe error envelopes; other API validation stays compatible."""

import logging

from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse

from src.application.dto.chat import ConsultationErrorResponse, PublicError
from src.application.services.consultation_errors import INTERNAL, INVALID_REQUEST, ConsultationExecutionError
from src.framework.observability.events import log_event


async def consultation_error_handler(request, exc):
    failure = exc.failure
    body = ConsultationErrorResponse(
        request_id=request.state.request_id,
        run_id=exc.run_id,
        error=PublicError(code=failure.code, message=failure.message, retryable=failure.retryable),
    )
    log_event(
        "consultation_failed",
        component="api.consultation",
        level=logging.ERROR if failure.status >= 500 else logging.WARNING,
        stage="consultation",
        code=failure.code,
        status_code=failure.status,
        run_id=exc.run_id,
    )
    headers = {"Retry-After": failure.retry_after} if failure.retry_after is not None else None
    return JSONResponse(body.model_dump(mode="json"), status_code=failure.status, headers=headers)


async def consultation_validation_handler(request, exc):
    if request.url.path == "/consultation":
        # Never echo submitted auth/key/path fields or raw rejected input.
        return await consultation_error_handler(request, ConsultationExecutionError(INVALID_REQUEST))
    return await request_validation_exception_handler(request, exc)


async def consultation_response_validation_handler(request, exc):
    if request.url.path != "/consultation":
        raise exc
    return await consultation_error_handler(
        request, ConsultationExecutionError(INTERNAL, run_id=getattr(request.state, "consultation_run_id", None))
    )


def install_consultation_handlers(app):
    app.add_exception_handler(ConsultationExecutionError, consultation_error_handler)
    app.add_exception_handler(RequestValidationError, consultation_validation_handler)
    app.add_exception_handler(ResponseValidationError, consultation_response_validation_handler)

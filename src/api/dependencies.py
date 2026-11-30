"""Internal-service authentication and application-owned dependencies."""

from secrets import compare_digest

from fastapi import Request, Security
from fastapi.security import APIKeyHeader

from src.application.services.consultation_errors import (
    UNAUTHORIZED,
    UNAVAILABLE,
    ConsultationExecutionError,
)

service_token_header = APIKeyHeader(
    name="X-AI-Service-Token", auto_error=False, description="Backend-to-AI service credential; not a user JWT."
)


def require_service_token(request: Request, token: str | None = Security(service_token_header)):
    configured = request.app.state.settings.security.consultation_service_token
    if configured is None:
        raise ConsultationExecutionError(UNAVAILABLE)
    if token is None or not compare_digest(token.encode("utf-8"), configured.get_secret_value().encode("utf-8")):
        raise ConsultationExecutionError(UNAUTHORIZED)


def get_chat_service(request: Request):
    return request.app.state.chat_service

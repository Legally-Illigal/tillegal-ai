"""Request/claim ownership of provider attempts, propagated across async/thread bridges."""

from contextlib import contextmanager
from contextvars import ContextVar

_scope: ContextVar[dict | None] = ContextVar("verification_attempt_scope", default=None)


def current_attempt_scope() -> dict:
    return dict(_scope.get() or {})


@contextmanager
def verification_attempt_scope(request_id: str, verification_id: str, claim_id: str):
    """Unique verification_id separates overlapping runs of the same request/draft."""
    token = _scope.set({"request_id": request_id, "verification_id": verification_id, "claim_id": claim_id})
    try:
        yield
    finally:
        _scope.reset(token)

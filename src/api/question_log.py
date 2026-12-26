"""Append-only question log for manual smoke testing of the consultation API.

Each consultation request appends one JSON line per lifecycle event to
``logs/questions.log`` so components (FE -> BE -> AI) can be verified manually.
Only request metadata, the user prompt, and business outcomes are recorded;
credentials and provider payloads are never written.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

LOG_PATH = Path(__file__).resolve().parents[2] / "logs" / "questions.log"


def append_question_log(entry: dict) -> None:
    """Append one JSON line; failures must never break the consultation flow."""
    record = {"ts": datetime.now(UTC).isoformat(), **entry}
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        return


def log_consultation_request(path: str, request_id: str, body) -> None:
    append_question_log(
        {
            "event": "request",
            "endpoint": path,
            "request_id": request_id,
            "prompt": body.prompt,
            "history_turns": len(body.history),
            "workflow_mode": getattr(body, "workflow_mode", None),
            "as_of_date": str(getattr(body, "as_of_date", None)),
        }
    )


def _field(record, name: str):
    """Read a field from a Pydantic model or an (aliased) dict payload."""
    if isinstance(record, dict):
        snake = "".join(part.lower() for part in name.split("_"))
        for key, value in record.items():
            normalized = key.replace("-", "_").lower()
            if normalized in {name, snake}:
                return value
        return None
    return getattr(record, name, None)


def log_consultation_response(path: str, request_id: str, response, duration_seconds: float) -> None:
    append_question_log(
        {
            "event": "response",
            "endpoint": path,
            "request_id": request_id,
            "run_id": _field(response, "run_id"),
            "workflow_status": _field(response, "workflow_status"),
            "stop_reason": _field(response, "stop_reason"),
            "verification_status": _field(response, "verification_status"),
            "verification_overall_status": _field(response, "verification_overall_status"),
            "citation_count": len(_field(response, "citations") or []),
            "duration_seconds": round(duration_seconds, 2),
        }
    )


def log_consultation_error(path: str, request_id: str, code: str, message: str) -> None:
    append_question_log(
        {
            "event": "error",
            "endpoint": path,
            "request_id": request_id,
            "error_code": code,
            "error_message": message,
        }
    )

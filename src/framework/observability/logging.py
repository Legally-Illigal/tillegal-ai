"""Logging setup for the service."""

import json
import logging
import os
import traceback
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any


class JsonLogFormatter(logging.Formatter):
    """Format log records as JSON for local logs and log collectors."""

    def format(self, record: logging.LogRecord) -> str:
        event_data = getattr(record, "event_data", None)
        if isinstance(event_data, dict):
            payload: dict[str, Any] = event_data
        else:
            payload = {
                "timestamp": datetime.fromtimestamp(record.created, UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z"),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
            for key in ("crawl_job_id", "crawl_date", "error_category", "error_message"):
                value = getattr(record, key, None)
                if value is not None:
                    payload[key] = value
            if record.exc_info is not None:
                error = record.exc_info[1]
                if error is not None:
                    payload["exception"] = f"{type(error).__name__}: {error}"
                    payload["traceback"] = "".join(traceback.format_exception(*record.exc_info, limit=None))
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


def _log_file_from_env() -> Path | None:
    """Resolve the optional file sink path from TILLEGAL_LOG_FILE.

    Relative paths anchor to the repository root so the sink location is
    independent of the process working directory.
    """
    configured = os.environ.get("TILLEGAL_LOG_FILE", "").strip()
    if not configured:
        return None
    path = Path(configured)
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[3] / path
    return path


def configure_logging(level: str) -> None:
    """Configure root logging to emit JSON while preserving existing handlers.

    When TILLEGAL_LOG_FILE is set, records are additionally appended to a
    rotating file so request traces survive after the process exits.
    """
    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    if not root_logger.handlers:
        root_logger.addHandler(logging.StreamHandler())
    log_file = _log_file_from_env()
    if log_file is not None:
        already_attached = any(
            isinstance(handler, RotatingFileHandler) and getattr(handler, "baseFilename", None) == str(log_file)
            for handler in root_logger.handlers
        )
        if not already_attached:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_file, maxBytes=20_000_000, backupCount=5, encoding="utf-8"
            )
            root_logger.addHandler(file_handler)
    formatter = JsonLogFormatter()
    for handler in root_logger.handlers:
        handler.setFormatter(formatter)

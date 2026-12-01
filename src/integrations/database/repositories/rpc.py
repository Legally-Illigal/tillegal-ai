"""Shared execution and safe error reporting for Supabase RPC calls."""

import asyncio
import logging
import re
import socket
import ssl
from collections.abc import Mapping
from time import perf_counter

import httpx
from postgrest.exceptions import APIError
from supabase import Client

logger = logging.getLogger(__name__)


class DatabaseRepositoryError(RuntimeError):
    """A database repository could not complete an operation."""


def classify_read_error(error):
    code = getattr(error, "code", None)
    code = code if isinstance(code, str) and re.fullmatch(r"(?:PGRST\d{3}|[0-9A-Z]{5})", code) else None
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    if status is None and code and code.isdigit() and 400 <= int(code) <= 599:
        status = int(code)
    elif status is None and code in {"PGRST301", "PGRST302", "PGRST303", "42501", "PGRST202"}:
        status = {"PGRST301": 401, "PGRST302": 401, "PGRST303": 401, "42501": 403, "PGRST202": 404}[code]
    seen = set()
    cause = error
    chain = []
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        chain.append(cause)
        cause = cause.__cause__ or cause.__context__
    timeout = next((type(e).__name__ for e in chain if isinstance(e, httpx.TimeoutException)), None)
    if code == "57014":
        timeout = "DatabaseStatementTimeout"
    if timeout:
        category = "TIMEOUT"
    elif any(isinstance(e, ssl.SSLError) for e in chain):
        category = "TLS_FAILURE"
    elif any(isinstance(e, socket.gaierror) for e in chain):
        category = "DNS_FAILURE"
    elif status in {401, 403}:
        category = "AUTHENTICATION" if status == 401 else "AUTHORIZATION"
    elif status == 429:
        category = "RATE_LIMIT"
    elif code in {"PGRST202", "42883"}:
        category = "MISSING_RPC"
    elif code in {"PGRST200", "PGRST204", "PGRST205", "42P01", "42703", "22P02"}:
        category = "SCHEMA_MISMATCH"
    elif isinstance(status, int) and 500 <= status <= 599:
        category = "SERVER_FAILURE"
    elif isinstance(error, httpx.NetworkError):
        category = "CONNECTION_FAILURE"
    elif isinstance(error, (ValueError, AttributeError)):
        category = "INVALID_RESPONSE"
    else:
        category = "DATABASE_READ_FAILURE"
    return {
        "category": category,
        "exception_class": type(error).__name__,
        "http_status": status,
        "code": code,
        "timeout_type": timeout,
        "transient_hint": category in {"TIMEOUT", "CONNECTION_FAILURE", "RATE_LIMIT", "SERVER_FAILURE"},
    }


class SupabaseRpcRepository:
    """Base adapter for synchronous Supabase RPC calls used by async workflows."""

    def __init__(self, client: Client) -> None:
        self._client = client

    async def call_rpc(self, function_name: str, parameters: Mapping[str, object]) -> object:
        started = perf_counter()
        try:
            response = await asyncio.to_thread(lambda: self._client.rpc(function_name, dict(parameters)).execute())
            return response.data
        except (APIError, httpx.HTTPError, ValueError, AttributeError) as error:
            details = classify_read_error(error)
            logger.warning(
                "supabase_rpc_failure",
                extra={
                    "database_diagnostic": {
                        "stage": "rpc",
                        "rpc": function_name,
                        "elapsed_ms": round((perf_counter() - started) * 1000, 2),
                        **details,
                    }
                },
            )
            failure = DatabaseRepositoryError(f"Supabase RPC '{function_name}' failed")
            failure.diagnostic = {"rpc": function_name, **details}
            raise failure from None

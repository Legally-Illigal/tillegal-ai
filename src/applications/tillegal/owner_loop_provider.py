"""Sync Judge/Summary provider bridge to one explicitly supplied async owner loop."""

import asyncio
import math
import re
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass

from src.applications.tillegal.agents.judge.support import GenerationError
from src.framework.llm.providers.gemini_adapter import GeminiProviderError


@dataclass(frozen=True)
class OwnerLoopProvider:
    """No SDK/env setup, hidden retry or new event loop. Call only from a worker.

    complete is the existing async StructuredCompletion boundary. output_schema
    is the full local contract; response_schema is the provider's wire projection.
    """

    complete: Callable[..., Awaitable[str]]
    model: str
    loop: asyncio.AbstractEventLoop
    output_schema: dict
    response_schema: dict
    timeout_seconds: float = 95
    mode = "live"
    provider_name = "gemini"
    structured_output = True

    def __post_init__(self):
        if not self.model.strip() or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError("PROVIDER_OPTIONS_INVALID")

    def prepare_request(self, messages):
        return self.complete.build_request(
            system=messages[0]["content"], user=messages[1]["content"], schema=deepcopy(self.response_schema),
        )

    async def count_request(self, request, *, model):
        if model != self.model:
            raise GenerationError("JUDGE_PACK_MODEL_MISMATCH")
        return await self.complete.count_request(request, model=model)

    def generate_prepared(self, request):
        return self._resolve(self.complete.generate_request(model=self.model, request=deepcopy(request)))

    def generate(self, messages):
        if not self.loop.is_running():
            raise GenerationError("PROVIDER_LOOP_UNAVAILABLE")
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is self.loop:
            raise GenerationError("PROVIDER_SYNC_CALL_ON_OWNER_LOOP")
        request = self.complete(
            model=self.model,
            system=messages[0]["content"],
            user=messages[1]["content"],
            schema=deepcopy(self.response_schema),
        )
        return self._resolve(request)

    def _resolve(self, request):
        try:
            current = asyncio.get_running_loop()
        except RuntimeError:
            current = None
        if current is self.loop:
            request.close()
            raise GenerationError("PROVIDER_SYNC_CALL_ON_OWNER_LOOP")
        if not self.loop.is_running():
            request.close()
            raise GenerationError("PROVIDER_LOOP_UNAVAILABLE")
        future = asyncio.run_coroutine_threadsafe(request, self.loop)
        try:
            return future.result(timeout=self.timeout_seconds)
        except TimeoutError:
            future.cancel()
            raise TimeoutError("PROVIDER_TIMEOUT") from None
        except GeminiProviderError as error:
            failure = GenerationError(error.code)
            # Preserve classified HTTP status and whitelisted preflight fields. Never attach raw response
            # bodies, SDK exception text, headers, prompts or credentials.
            status = error.http_status
            failure.metadata = {"http_status": status} if type(status) is int and 100 <= status <= 599 else {}
            diagnostic = getattr(error, "diagnostics", None)
            if isinstance(diagnostic, dict):
                safe = {
                    k: diagnostic[k]
                    for k in ("input_token_count", "configured_input_token_limit")
                    if k in diagnostic and (type(diagnostic[k]) is int or diagnostic[k] is None)
                }
                if diagnostic.get("reason") in {"INVALID_TOKEN_COUNT", "INPUT_TOKEN_LIMIT_EXCEEDED"}:
                    safe["reason"] = diagnostic["reason"]
                if diagnostic.get("count_value_type") in {"int", "float", "str", "bool", "NoneType", "dict", "list"}:
                    safe["count_value_type"] = diagnostic["count_value_type"]
                value = diagnostic.get("request_sha256")
                if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value):
                    safe["request_sha256"] = value
                if safe:
                    failure.metadata["preflight"] = safe
            raise failure from None

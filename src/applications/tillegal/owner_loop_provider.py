"""Sync Judge/Summary provider bridge to one explicitly supplied async owner loop."""

import asyncio
import math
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
        future = asyncio.run_coroutine_threadsafe(request, self.loop)
        try:
            return future.result(timeout=self.timeout_seconds)
        except TimeoutError:
            future.cancel()
            raise TimeoutError("PROVIDER_TIMEOUT") from None
        except GeminiProviderError as error:
            failure = GenerationError(error.code)
            # Preserve only the classified HTTP status. Never attach raw response
            # bodies, SDK exception text, headers, prompts or credentials.
            status = error.http_status
            failure.metadata = {"http_status": status} if type(status) is int and 100 <= status <= 599 else {}
            raise failure from None

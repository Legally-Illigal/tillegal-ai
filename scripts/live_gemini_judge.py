"""Live Gemini transport; full Judge validation remains local."""

import asyncio

from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
from src.applications.tillegal.agents.judge.support import GenerationError
from src.framework.llm.providers.gemini_adapter import GeminiProviderError, GeminiStructuredCompletion


def wire_schema(value):
    omitted = {
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
        "pattern",
        "format",
        "minimum",
        "maximum",
    }
    if isinstance(value, dict):
        return {k: wire_schema(v) for k, v in value.items() if k not in omitted}
    if isinstance(value, list):
        return [wire_schema(v) for v in value]
    return value


class LiveGeminiJudge:
    mode = "live"
    provider_name = "gemini"
    structured_output = True
    output_schema = OUTPUT_SCHEMA

    def __init__(self, api_key, model, *, loop=None):
        self.api_key = api_key
        self.model = model
        self.loop = loop

    def generate(self, messages):
        completion = GeminiStructuredCompletion(self.api_key, timeout_seconds=90, max_output_tokens=8192)
        try:
            request = completion(
                model=self.model,
                system=messages[0]["content"],
                user=messages[1]["content"],
                schema=wire_schema(self.output_schema),
            )
            if self.loop is None:
                return asyncio.run(request)
            if not self.loop.is_running():
                request.close()
                raise GenerationError("PROVIDER_LOOP_UNAVAILABLE")
            try:
                current = asyncio.get_running_loop()
            except RuntimeError:
                current = None
            if current is self.loop:
                request.close()
                raise GenerationError("PROVIDER_SYNC_CALL_ON_OWNER_LOOP")
            # Called by the graph's sync-agent worker; SDK tasks stay on the owner loop.
            future = asyncio.run_coroutine_threadsafe(request, self.loop)
            try:
                return future.result(timeout=95)
            except TimeoutError:
                future.cancel()
                raise TimeoutError("GEMINI_TIMEOUT") from None
        except GeminiProviderError as error:
            raise GenerationError(error.code) from None

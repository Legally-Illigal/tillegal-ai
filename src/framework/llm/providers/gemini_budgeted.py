"""Budgeted native Gemini completion, compatible with the existing async completion port.

The original LiteLLM adapter is unchanged. Native countTokens is required here to
bound all paid calls, including calls made by upstream agents in opt-in Verify CLI.
"""

import asyncio
import json
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from time import perf_counter

import httpx
from pydantic import SecretStr

from src.applications.tillegal.agents.judge.support import GenerationText
from src.applications.tillegal.agents.verify.binding import strict_loads
from src.framework.llm.attempt_scope import current_attempt_scope
from src.framework.llm.providers.gemini_adapter import GeminiProviderError

# Standard uncached USD/1M. 3.6 uses the higher published January2027 rates,
# conservatively above the November2026 temporary rate. No tools/batch/cache.
RATES = {
    "gemini-3.6-flash": (Decimal("1.50"), Decimal("7.50")),
    "gemini-3.5-flash-lite": (Decimal("0.30"), Decimal("2.50")),
    # 3.1 flash-lite sits between 3.5 lite and 3.6 on the published ladder;
    # rates are held conservatively above the 3.5 lite tier.
    "gemini-3.1-flash-lite": (Decimal("0.45"), Decimal("3.00")),
}
BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models/"


def provider_schema(value):
    """Project wire-only constraints like the existing Judge adapter; local guards retain them.

    Large array bounds expand Gemini's constrained-decoding grammar. Omit those
    hints on the wire, infer types for enum-only legacy schemas, and validate
    all original bounds/uniqueness/reference rules after generation.
    """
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
        "title",
    }
    if isinstance(value, dict):
        result = {k: provider_schema(v) for k, v in value.items() if k not in omitted}
        if "enum" in result and "type" not in result:
            values = result["enum"]
            if all(isinstance(v, str) for v in values):
                result["type"] = "string"
        return result
    if isinstance(value, list):
        return [provider_schema(v) for v in value]
    return value


def build_request(*, system: str, user: str, schema: dict, max_output_tokens: int) -> dict:
    """Single secret-free wire representation for packing, countTokens and generation."""
    return {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": 0,
            "candidateCount": 1,
            "maxOutputTokens": max_output_tokens,
            "thinkingConfig": {"thinkingLevel": "MINIMAL"},
            "responseMimeType": "application/json",
            "responseJsonSchema": provider_schema(schema),
        },
    }


@dataclass
class GenerationBudget:
    path: Path
    max_attempts: int = 20
    max_usd: Decimal = Decimal("0.50")

    def __post_init__(self):
        self.path = Path(self.path)
        self.max_usd = Decimal(str(self.max_usd))
        if (
            type(self.max_attempts) is not int
            or not 1 <= self.max_attempts <= 20
            or not 0 < self.max_usd <= Decimal("0.50")
        ):
            raise ValueError("GEMINI_INVALID_BUDGET")
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read(self):
        if not self.path.exists():
            return []
        rows = strict_loads(self.path.read_bytes())
        if not isinstance(rows, list) or any(
            not isinstance(r, dict) or r.get("attempt") != i + 1 or Decimal(str(r.get("reserved_usd", -1))) <= 0
            for i, r in enumerate(rows)
        ):
            raise GeminiProviderError("GEMINI_LEDGER_INVALID")
        return rows

    def _write(self, rows):
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(rows, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        temporary.replace(self.path)

    def _locked(self, operation):
        lock = self.path.with_suffix(self.path.suffix + ".lock")
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise GeminiProviderError("GEMINI_LEDGER_BUSY") from None
        try:
            os.close(fd)
            return operation()
        finally:
            lock.unlink()

    def reserve(self, model: str, stage: str, max_input: int, max_output: int) -> int:
        if model not in RATES:
            raise GeminiProviderError("GEMINI_PRICE_UNBOUNDED")
        rate_in, rate_out = RATES[model]
        cost = (Decimal(max_input) * rate_in + Decimal(max_output) * rate_out) / Decimal(1000000)

        def operation():
            rows = self._read()
            if (
                len(rows) >= self.max_attempts
                or sum((Decimal(str(r["reserved_usd"])) for r in rows), Decimal(0)) + cost > self.max_usd
            ):
                raise GeminiProviderError("GEMINI_BUDGET_EXHAUSTED")
            if any(r.get("error_code") == "GEMINI_USAGE_CAP_VIOLATION" for r in rows):
                raise GeminiProviderError("GEMINI_USAGE_CAP_VIOLATION_STOP")
            # Only completed attempts count toward repeated-failure detection; rows
            # still RESERVED_BEFORE_POST belong to concurrent claims in flight.
            completed = [r for r in rows if r.get("state") != "RESERVED_BEFORE_POST"]
            if len(completed) >= 2 and all(
                r.get("error_code") is not None or r.get("state") != "FINISHED" for r in completed[-2:]
            ):
                raise GeminiProviderError("GEMINI_REPEATED_FAILURE_STOP")
            index = len(rows) + 1
            rows.append(
                {
                    "attempt": index,
                    "model": model,
                    "stage": stage,
                    **current_attempt_scope(),
                    "reserved_usd": float(cost),
                    "state": "RESERVED_BEFORE_POST",
                    "usage": None,
                    "estimated_cost_usd": None,
                }
            )
            self._write(rows)
            return index

        return self._locked(operation)

    def finish(self, attempt: int, information: dict):
        def operation():
            rows = self._read()
            if not 1 <= attempt <= len(rows):
                raise GeminiProviderError("GEMINI_LEDGER_INVALID")
            rows[attempt - 1].update(information)
            self._write(rows)

        self._locked(operation)

    def entries(self) -> list[dict]:
        return self._read()


@dataclass
class BudgetedGeminiCompletion:
    api_key: SecretStr = field(repr=False)
    budget: GenerationBudget
    stage: str = "verify"
    timeout_seconds: float = 60
    max_input_tokens: int = 4000
    max_output_tokens: int = 2048
    audit_content: bool = False
    generation_pacer: object | None = None
    transient_retries: int = 2

    def __post_init__(self):
        if not self.api_key.get_secret_value().strip() or not 45 <= self.timeout_seconds <= 120:
            raise ValueError("GEMINI_INVALID_OPTIONS")
        if not 128 <= self.max_output_tokens <= 4096 or not 128 <= self.max_input_tokens <= 16000:
            raise ValueError("GEMINI_INVALID_OPTIONS")
        if type(self.transient_retries) is not int or not 0 <= self.transient_retries <= 5:
            raise ValueError("GEMINI_INVALID_OPTIONS")

    async def __call__(self, *, model: str, system: str, user: str, schema: dict) -> str:
        if model not in RATES or not re.fullmatch(r"[a-z0-9.-]+", model):
            raise GeminiProviderError("GEMINI_PRICE_UNBOUNDED")
        request = self.build_request(system=system, user=user, schema=schema)
        return await self.generate_request(model=model, request=request)

    def build_request(self, *, system, user, schema):
        return build_request(system=system, user=user, schema=schema, max_output_tokens=self.max_output_tokens)

    async def count_request(self, request, *, model):
        # Packing preflight only: never generates text or reserves generation budget.
        if model not in RATES:
            raise GeminiProviderError("GEMINI_PRICE_UNBOUNDED")
        async with asyncio.timeout(self.timeout_seconds):
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                for retry in range(self.transient_retries + 1):
                    try:
                        counted = await client.post(
                            BASE_URL + model + ":countTokens",
                            headers={"x-goog-api-key": self.api_key.get_secret_value()},
                            json={"generateContentRequest": {"model": "models/" + model, **request}},
                        )
                    except httpx.TransportError as exc:
                        code = ("GEMINI_COUNTER_TIMEOUT" if isinstance(exc, httpx.TimeoutException)
                                else "GEMINI_COUNTER_NETWORK_ERROR")
                        if retry == self.transient_retries:
                            raise GeminiProviderError(code) from None
                    else:
                        if counted.status_code == 200:
                            try:
                                tokens = counted.json().get("totalTokens")
                            except (ValueError, AttributeError):
                                raise GeminiProviderError("GEMINI_COUNTER_RESPONSE_INVALID", 200) from None
                            if type(tokens) is not int or tokens <= 0:
                                raise GeminiProviderError("GEMINI_COUNTER_RESPONSE_INVALID", 200)
                            return tokens
                        if counted.status_code not in (429, 500, 502, 503, 504, 529) or retry == self.transient_retries:
                            raise GeminiProviderError("GEMINI_TOKEN_PREFLIGHT_FAILED", counted.status_code)
                    await asyncio.sleep(min(5 * 2**retry, 20))

    async def generate_request(self, *, model, request):
        if model not in RATES or not re.fullmatch(r"[a-z0-9.-]+", model):
            raise GeminiProviderError("GEMINI_PRICE_UNBOUNDED")
        # Detach once; the same body is counted and posted, including wire schema/config.
        from copy import deepcopy
        request = deepcopy(request)
        headers = {"x-goog-api-key": self.api_key.get_secret_value()}
        attempt = None
        info = {"state": "INTERRUPTED_UNKNOWN_USAGE", "error_code": "GEMINI_INTERRUPTED", "usage": None}
        start = perf_counter()
        try:
            async with asyncio.timeout(self.timeout_seconds):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(self.timeout_seconds, connect=5),
                    transport=httpx.AsyncHTTPTransport(retries=0),
                ) as client:
                    available = await client.get(BASE_URL + model, headers=headers)
                    if available.status_code != 200 or "generateContent" not in available.json().get(
                        "supportedGenerationMethods", []
                    ):
                        raise GeminiProviderError("GEMINI_MODEL_UNAVAILABLE", available.status_code)
                    counted = await client.post(
                        BASE_URL + model + ":countTokens",
                        headers=headers,
                        json={"generateContentRequest": {"model": "models/" + model, **request}},
                    )
                    if counted.status_code != 200:
                        raise GeminiProviderError("GEMINI_TOKEN_PREFLIGHT_FAILED", counted.status_code)
                    tokens = counted.json().get("totalTokens")
                    if type(tokens) is not int or tokens <= 0 or tokens > self.max_input_tokens:
                        valid = type(tokens) is int and tokens > 0
                        code = "GEMINI_INPUT_TOKEN_LIMIT" if valid else "GEMINI_TOKEN_PREFLIGHT_FAILED"
                        diagnostic = {
                            "input_token_count": tokens if type(tokens) is int else None,
                            "configured_input_token_limit": self.max_input_tokens,
                            "count_value_type": type(tokens).__name__,
                            "reason": "INPUT_TOKEN_LIMIT_EXCEEDED" if valid else "INVALID_TOKEN_COUNT",
                            "stage": self.stage,
                            "request_sha256": __import__("hashlib")
                            .sha256(json.dumps(request, sort_keys=True, ensure_ascii=False).encode("utf-8"))
                            .hexdigest(),
                            **current_attempt_scope(),
                        }

                        def persist():
                            with self.budget.path.with_suffix(".preflight.jsonl").open("a", encoding="utf-8") as handle:
                                handle.write(json.dumps({**diagnostic, "error_code": code}) + "\n")

                        self.budget._locked(persist)
                        error = GeminiProviderError(code)
                        error.diagnostics = diagnostic
                        raise error
                    attempt = self.budget.reserve(model, self.stage, self.max_input_tokens, self.max_output_tokens)
                    # Transient provider errors (429/5xx) are retried with short backoff; the
                    # total number of attempts is bounded and each attempt is still one POST.
                    response = None
                    for retry in range(self.transient_retries + 1):
                        if self.generation_pacer is not None:
                            await self.generation_pacer.acquire(model)
                        response = await client.post(
                            BASE_URL + model + ":generateContent", headers=headers, json=request
                        )
                        if response.status_code not in (429, 500, 502, 503, 529) or retry == self.transient_retries:
                            break
                        await asyncio.sleep(min(2**retry, 4))
                    info = {
                        "state": "FINISHED",
                        "http_status": response.status_code,
                        "preflight_tokens": tokens,
                        "error_code": None,
                        "usage": None,
                    }
                    if response.status_code != 200:
                        code = {503: "GEMINI_SERVICE_UNAVAILABLE", 429: "GEMINI_RATE_LIMITED"}.get(
                            response.status_code, "GEMINI_HTTP_" + str(response.status_code)
                        )
                        raise GeminiProviderError(code, response.status_code)
                    body = response.json()
                    usage = body.get("usageMetadata", {})
                    info.update(returned_model=body.get("modelVersion"), usage=usage)
                    if self.audit_content:
                        info.update(request=request, raw_response=body)
                    prompt = usage.get("promptTokenCount")
                    output = usage.get("candidatesTokenCount")
                    thinking = usage.get("thoughtsTokenCount")
                    # If thoughts are omitted, reconcile total rather than blindly setting them to zero.
                    total = usage.get("totalTokenCount")
                    if all(type(v) is int for v in (prompt, output, total)):
                        billed_output = total - prompt
                        if (
                            billed_output < output
                            or prompt > self.max_input_tokens
                            or billed_output > self.max_output_tokens
                        ):
                            raise GeminiProviderError("GEMINI_USAGE_CAP_VIOLATION")
                        a, b = RATES[model]
                        info["estimated_cost_usd"] = float((prompt * a + billed_output * b) / Decimal(1000000))
                    choices = body.get("candidates", [])
                    if len(choices) != 1 or choices[0].get("finishReason") != "STOP":
                        raise GeminiProviderError("GEMINI_INCOMPLETE_RESPONSE")
                    content = "".join(
                        p.get("text", "")
                        for p in choices[0].get("content", {}).get("parts", [])
                        if not p.get("thought")
                    )
                    strict_loads(content, max_bytes=65536)
                    return GenerationText(
                        content,
                        {
                            "requested_model": model,
                            "returned_model": body.get("modelVersion"),
                            "usage": usage,
                            "stop_reason": "STOP",
                            "http_status": 200,
                            "latency_ms": round((perf_counter() - start) * 1000, 3),
                            "attempt": attempt,
                            "estimated_cost_usd": info.get("estimated_cost_usd"),
                            "thinking_tokens": thinking,
                        },
                    )
        except (TimeoutError, httpx.TimeoutException):
            info["error_code"] = "GEMINI_TIMEOUT"
            raise GeminiProviderError("GEMINI_TIMEOUT") from None
        except GeminiProviderError as exc:
            info["error_code"] = exc.code
            raise
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            info["error_code"] = "GEMINI_INVALID_RESPONSE"
            raise GeminiProviderError("GEMINI_INVALID_RESPONSE") from None
        finally:
            if attempt is not None:
                info["latency_seconds"] = round(perf_counter() - start, 3)
                # Guard against accidentally echoing a configured secret in model output/errors.
                serialized = json.dumps(info, ensure_ascii=False).replace(self.api_key.get_secret_value(), "[REDACTED]")
                self.budget.finish(attempt, json.loads(serialized))

"""Viettel AI Gateway structured completion over direct httpx.

OpenAI-compatible endpoint (netmind.viettel.vn) hosting GLM chat models. Error codes
intentionally reuse the GEMINI_* names so judge retry classification
(RETRYABLE_JUDGE_CODES) and consultation error mapping keep working unchanged.

Deliberately NOT LiteLLM: the gateway probe suite (2026-12-25) showed litellm's
acompletion hanging indefinitely for bridge-scheduled calls inside the uvicorn
process, while raw httpx on the same loop completes in 0.4-3.6s at judge-sized
inputs. httpx is already the service's async HTTP stack (Supabase integration).

GLM notes (probed 2026-12-25 against zai-org/GLM-5.3-Flash):
- Reasoning is always on and lands in ``message.reasoning_content``; the final
  answer is in ``message.content``. This adapter reads content only.
- ``response_format: {"type": "json_object"}`` is honored.
- The gateway ignores disable-thinking parameters, so output budgets must leave
  headroom for reasoning tokens: the wire request uses
  max(requested, _MIN_OUTPUT_TOKENS).
- No generation pacing: the gateway is private capacity, not a shared free tier.
"""

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
from pydantic import SecretStr

from src.framework.llm.providers.gemini_budgeted import provider_schema

_LOGGER = logging.getLogger("tillegal.llm.viettel")


class ViettelProviderError(RuntimeError):
    """Safe diagnostics only; upstream messages, headers and bodies stay private."""

    def __init__(self, code: str, http_status: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.http_status = http_status


_MIN_OUTPUT_TOKENS = 8192
_MAX_OUTPUT_TOKENS = 16384
_MAX_CONTENT_CHARS = 32000

_STATUS_CODES = {
    400: "GEMINI_INVALID_REQUEST",
    401: "GEMINI_AUTHENTICATION_FAILED",
    403: "GEMINI_PERMISSION_DENIED",
    404: "GEMINI_MODEL_NOT_FOUND",
    429: "GEMINI_RATE_LIMITED",
}


@dataclass(frozen=True)
class ViettelStructuredCompletion:
    api_key: SecretStr = field(repr=False)
    base_url: str = ""
    configured_model: str = ""
    timeout_seconds: float = 60
    max_output_tokens: int = 4096
    max_retries: int = 1
    reasoning_effort: str = "low"
    # Audit parity with BudgetedGeminiCompletion: when enabled, every call appends
    # one JSONL line (prompt payload + raw gateway response) to ``audit_ledger``.
    audit_content: bool = False
    audit_ledger: Path | None = None
    stage: str = ""

    def __post_init__(self) -> None:
        if not self.api_key.get_secret_value().strip():
            raise ValueError("VIETTEL_API_KEY_REQUIRED")
        if not self.base_url.strip() or not self.base_url.startswith("https://"):
            raise ValueError("VIETTEL_BASE_URL_REQUIRED")
        if not self.configured_model.strip():
            raise ValueError("VIETTEL_MODEL_REQUIRED")
        if not 0 < self.timeout_seconds < float("inf") or not 128 <= self.max_output_tokens <= _MAX_OUTPUT_TOKENS:
            raise ValueError("VIETTEL_INVALID_OPTIONS")
        if type(self.max_retries) is not int or not 0 <= self.max_retries <= 5:
            raise ValueError("VIETTEL_INVALID_OPTIONS")
        if self.reasoning_effort not in {"", "minimal", "low", "medium", "high"}:
            raise ValueError("VIETTEL_INVALID_OPTIONS")

    @property
    def effective_output_tokens(self) -> int:
        return min(max(self.max_output_tokens, _MIN_OUTPUT_TOKENS), _MAX_OUTPUT_TOKENS)

    def _audit(self, info: dict[str, object]) -> None:
        """Append one audit line; audit failures must never break the LLM call."""
        if not self.audit_content or self.audit_ledger is None:
            return
        try:
            self.audit_ledger.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_ledger.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(info, ensure_ascii=False, default=str) + "\n")
        except OSError:
            _LOGGER.warning("viettel_audit_write_failed path=%s", self.audit_ledger)

    async def __call__(self, *, model: str, system: str, user: str, schema: dict) -> str:
        """Return JSON text; agents remain the strict validation owners.

        ``model`` is accepted for call-site compatibility but the gateway model is
        fixed by configuration, mirroring how agents carry provider-local names.
        """
        logger = logging.getLogger("tillegal.llm.viettel")
        started = time.perf_counter()
        schema_block = json.dumps(provider_schema(schema), ensure_ascii=False)
        system_with_schema = (
            f"{system}\n\n[OUTPUT FORMAT]\nTrả về DUY NHẤT một object JSON hợp lệ theo schema sau. "
            f"Không thêm giải thích, không bọc trong markdown.\n{schema_block}\n"
            "QUAN TRỌNG: các trường trích dẫn nguyên văn (facts[].text, facts[].source_quote, "
            "các trường *_quote) PHẢI là chuỗi con nguyên văn của câu hỏi/ngữ cảnh được cung cấp — "
            "copy đúng từng ký tự, tuyệt đối không diễn giải, không tóm tắt, không thêm lời dẫn "
            "kiểu 'Người dùng hỏi...'."
        )
        payload = {
            "model": self.configured_model,
            "messages": [
                {"role": "system", "content": system_with_schema},
                {"role": "user", "content": user},
            ],
            # Guided decoding: the gateway (vLLM-backed) enforces the schema at
            # decode time, the same guarantee Gemini's responseSchema gave agents.
            # Falls back to plain json_object if the gateway rejects the format.
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "structured_output",
                    "schema": provider_schema(schema),
                    "strict": True,
                },
            },
            "temperature": 0,
            "max_tokens": self.effective_output_tokens,
        }
        # GLM keeps reasoning always-on by default (~7k tokens at judge-sized inputs,
        # which exhausts the output budget before any JSON is emitted). "low" is the
        # gateway-accepted value that yields zero reasoning tokens (probed 2026-12-25).
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        headers = {
            "Authorization": f"Bearer {self.api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url.rstrip('/')}/chat/completions"

        info: dict[str, object] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "stage": self.stage,
            "model": self.configured_model,
            "state": "ERROR",
            "attempt": 0,
            "http_status": None,
            "usage": None,
            "reasoning_chars": None,
            "content_chars": None,
            "latency_seconds": None,
            "error_code": None,
        }
        attempts = 1 + self.max_retries
        guided = True
        info["request"] = payload
        try:
            for attempt in range(1, attempts + 1):
                try:
                    async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                        response = await client.post(url, headers=headers, json=payload)
                except httpx.TimeoutException:
                    logger.warning(
                        "viettel_call_timeout after=%.2fs attempt=%d timeout_seconds=%s",
                        time.perf_counter() - started,
                        attempt,
                        self.timeout_seconds,
                    )
                    raise TimeoutError("GEMINI_TIMEOUT") from None
                except httpx.HTTPError as error:
                    logger.warning(
                        "viettel_request_failed after=%.2fs attempt=%d type=%s message=%s",
                        time.perf_counter() - started,
                        attempt,
                        type(error).__name__,
                        str(error)[:300],
                    )
                    code = (
                        "GEMINI_RATE_LIMITED" if isinstance(error, httpx.HTTPStatusError) else "GEMINI_REQUEST_FAILED"
                    )
                    raise ViettelProviderError(code) from None

                if response.status_code == 400 and guided:
                    # Gateway without guided-decoding support: degrade to json_object,
                    # where the prompt-embedded schema plus agent-side validation hold.
                    logger.warning("viettel_guided_decoding_rejected status=400 falling_back_to_json_object")
                    payload["response_format"] = {"type": "json_object"}
                    guided = False
                    continue
                if response.status_code in (500, 502, 503, 504) and attempt < attempts:
                    logger.warning(
                        "viettel_transient_status after=%.2fs attempt=%d status=%d",
                        time.perf_counter() - started,
                        attempt,
                        response.status_code,
                    )
                    continue
                break

            if response.status_code != 200:
                code = _STATUS_CODES.get(
                    response.status_code,
                    "GEMINI_SERVICE_UNAVAILABLE" if response.status_code >= 500 else "GEMINI_REQUEST_FAILED",
                )
                logger.warning(
                    "viettel_http_error after=%.2fs status=%d code=%s",
                    time.perf_counter() - started,
                    response.status_code,
                    code,
                )
                raise ViettelProviderError(code, response.status_code)

            try:
                body = response.json()
                choice = body["choices"][0]
                finish_reason = choice.get("finish_reason")
                message = choice.get("message") or {}
                content = message.get("content")
                reasoning_chars = len(message.get("reasoning_content") or "")
                usage = body.get("usage") or {}
                if finish_reason != "stop":
                    raise ValueError("Incomplete or blocked response")
                if not isinstance(content, str) or not 1 <= len(content) <= _MAX_CONTENT_CHARS:
                    raise ValueError("Missing or oversized content")
            except (AttributeError, IndexError, KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
                logger.warning(
                    "viettel_response_contract_invalid after=%.2fs finish=%r content_type=%s reasoning_chars=%s "
                    "completion_tokens=%s prompt_tokens=%s error=%s",
                    time.perf_counter() - started,
                    finish_reason if isinstance(finish_reason, str) else None,
                    type(content).__name__,
                    reasoning_chars if isinstance(reasoning_chars, int) else None,
                    usage.get("completion_tokens"),
                    usage.get("prompt_tokens"),
                    type(error).__name__,
                )
                raise ViettelProviderError("GEMINI_RESPONSE_CONTRACT_INVALID") from None
            logger.info(
                "viettel_call_ok after=%.2fs content_len=%d completion_tokens=%s",
                time.perf_counter() - started,
                len(content),
                usage.get("completion_tokens"),
            )
            info.update(
                state="FINISHED",
                attempt=attempt,
                http_status=response.status_code,
                usage=usage,
                reasoning_chars=reasoning_chars,
                content_chars=len(content),
                latency_seconds=round(time.perf_counter() - started, 3),
                error_code=None,
            )
            if self.audit_content:
                # Full audit parity with BudgetedGeminiCompletion: prompt payload
                # plus the raw gateway response (content + reasoning + usage).
                info["raw_response"] = body
            return content
        except ViettelProviderError as error:
            info["error_code"] = error.code
            raise
        except TimeoutError:
            info["error_code"] = "GEMINI_TIMEOUT"
            raise
        except Exception as error:  # pragma: no cover - defensive audit trail
            info["error_code"] = type(error).__name__
            raise
        finally:
            info["latency_seconds"] = round(time.perf_counter() - started, 3)
            self._audit(info)

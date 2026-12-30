"""Pre-generation sufficiency Judge; output is the final Judge contract directly."""

import json
import re
from copy import deepcopy
from dataclasses import dataclass
from time import perf_counter
from typing import Protocol

from src.applications.tillegal.agents.judge.prompts import (
    ANSWERABILITY_PROMPT,
    ANSWERABILITY_PROMPT_VERSION,
    PACKED_SCOPE_PROMPT,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
)
from src.applications.tillegal.agents.judge.schemas import (
    OUTPUT_SCHEMA,
    JudgeError,
    anthropic_output_schema,
    error_result,
    validate_input,
    validate_output,
)
from src.applications.tillegal.agents.judge.support import GenerationError, GenerationText, canonical_json, strict_json


class JudgeProvider(Protocol):
    mode: str
    model: str

    def generate(self, messages: list[dict]) -> str: ...


@dataclass(frozen=True)
class JudgeLimits:
    # Measures the FULL messages (system prompt + instructions + input payload),
    # unlike AccumulationLimits.max_judge_input_bytes which measures the input
    # payload alone. Prompt overhead is ~10-17KB (system + answerability +
    # incremental/correction instructions), so the judge ceiling must stay ABOVE
    # the projection ceiling (128000) by more than that overhead.
    max_input_bytes: int = 160000
    max_output_chars: int = 24000

    def __post_init__(self):
        if (
            type(self.max_input_bytes) is not int
            or not 1024 <= self.max_input_bytes <= 160000
            or type(self.max_output_chars) is not int
            or not 128 <= self.max_output_chars <= 65536
        ):
            raise JudgeError("JUDGE_CONFIGURATION_ERROR")


def build_judge_messages(value, *, answerability=False):
    """Pure prompt construction, also used for auditing oversized baseline prompts."""
    return [
        {
            "role": "system",
            "content": SYSTEM_PROMPT
            + (ANSWERABILITY_PROMPT if answerability else "")
            + (PACKED_SCOPE_PROMPT if value.get("context", {}).get("packing_scope") else "")
            + (
                "\nĐánh giá CỤC BỘ batch nguồn này, không phải verdict toàn archive. "
                "Ghi điều kiện, ngoại lệ và mâu thuẫn trong explanation, kèm evidence IDs. "
                "Nguồn liên quan nhưng chưa đủ cũng cần ghi trong issue_checks. "
                "Không coi batch không có căn cứ là toàn archive không có căn cứ."
                if value.get("context", {}).get("batch_scope")
                else ""
            )
            + "\nPROMPT_VERSION="
            + (ANSWERABILITY_PROMPT_VERSION if answerability else PROMPT_VERSION)
            + "\nOUTPUT_SCHEMA="
            + json.dumps(OUTPUT_SCHEMA, ensure_ascii=False),
        },
        {"role": "user", "content": canonical_json(value).decode("utf-8")},
    ]


def judge_messages(value, limits=None, *, answerability=False):
    limits = limits or JudgeLimits()
    messages = build_judge_messages(value, answerability=answerability)
    if len(canonical_json(messages)) > limits.max_input_bytes:
        raise JudgeError("JUDGE_INPUT_LIMIT")
    return messages


class FixtureJudgeProvider:
    """Replay an explicitly supplied response. No semantic evaluation or keyword rules."""

    mode = "mock"
    model = "fixture-replay-no-semantic-evaluation"

    def __init__(self, response):
        self.response = deepcopy(response)

    def generate(self, messages):
        return self.response if isinstance(self.response, str) else json.dumps(self.response, ensure_ascii=False)


class JudgeAgent:
    def __init__(self, provider: JudgeProvider, limits=None, context_packer=None):
        self.context_packer = context_packer
        self.provider = provider
        self.limits = limits or JudgeLimits()

    @staticmethod
    def _batch_safe_metadata(metadata):
        return {
            k: deepcopy(v)
            for k, v in metadata.items()
            if k in {"requested_model", "returned_model", "usage", "stop_reason", "http_status", "latency_ms"}
        }

    def evaluate(
        self,
        value,
        *,
        telemetry=None,
        prepared_request=None,
        previous_assessment=None,
        current_adapted=None,
        correction_code=None,
    ):
        """Return Judge output only; optional caller-owned telemetry dict is separate.

        No automatic retry. The provider must enforce its I/O timeout. A custom
        synchronous provider cannot be forcibly cancelled here; use an outer
        worker/process deadline in the Orchestrator when needed.
        """
        started, stage = perf_counter(), "input"
        info = {
            "prompt_version": ANSWERABILITY_PROMPT_VERSION if prepared_request is None else PROMPT_VERSION,
            "model": getattr(self.provider, "model", None),
            "provider_mode": getattr(self.provider, "mode", None),
            "provider_name": getattr(self.provider, "provider_name", None),
            "provider_calls": 0,
            "error_code": None,
            "stage": stage,
        }
        try:
            validated = validate_input(value)
            # Bound all input, including the empty-evidence fast path, without slicing.
            # Versioned legacy codec remains unchanged for packed/batch manifests.
            # Direct Judge (the current experiment) uses the answerability rubric.
            incremental = None
            if previous_assessment is not None and current_adapted is not None and prepared_request is None:
                from .incremental import PROMPT, project

                incremental = project(current_adapted, previous_assessment)
            if incremental is None:
                messages = judge_messages(validated, self.limits, answerability=prepared_request is None)
            else:
                payload, manifest = incremental
                messages = build_judge_messages(payload, answerability=True)
                messages[0]["content"] += PROMPT
                if len(canonical_json(messages)) > self.limits.max_input_bytes:
                    raise JudgeError("JUDGE_INPUT_LIMIT")
                info["incremental_context"] = manifest
            if correction_code is not None:
                if prepared_request is not None or correction_code not in {
                    "INVALID_OUTPUT_CONSISTENCY",
                    "INVALID_OUTPUT_REFERENCE",
                    "JUDGE_INCREMENTAL_UNREAD_REFERENCE",
                }:
                    raise JudgeError("JUDGE_CORRECTION_INVALID")
                messages[0]["content"] += (
                    f"\nLượt trước bị validator từ chối vì {correction_code}. "
                    "Sao chép nguyên vẹn issue_id/evidence_id từ đầu vào; không dùng chunk_id, UUID, "
                    "không rút gọn hay tạo ID. next_queries.target_issue_id phải là issue_id đã cấp. "
                    "Đánh giá lại cùng evidence, không thay nhãn để ép đạt: coverage=none phải có "
                    "evidence_ids=[]; coverage=partial/full phải có nguồn hỗ trợ liên quan. "
                    "usable_evidence_ids chỉ được nằm trong các issue_checks. SUFFICIENT chỉ khi "
                    "mọi issue full, không missing_items/next_queries và toàn bộ nguồn tham chiếu "
                    "đều usable; INSUFFICIENT phải có missing_items và ít nhất một issue chưa full. "
                    "Không tự sửa thành full hay usable nếu nội dung không hỗ trợ. "
                    "Trả JSON đầy đủ theo schema; không thêm lời giải thích ngoài JSON."
                )
                if correction_code == "JUDGE_INCREMENTAL_UNREAD_REFERENCE":
                    messages[0]["content"] += (
                        "Cụ thể với nguồn previous_assessment_reference (chỉ có ID, không có nội dung): "
                        "chỉ được đưa vào evidence_ids của một issue nếu nguồn đó ĐÃ nằm trong "
                        "issue_checks của previous_assessment cho cùng issue_id; nếu không, loại khỏi "
                        "evidence_ids và chỉ nêu nhu cầu đọc lại trong missing_items/next_queries."
                    )
                if len(canonical_json(messages)) > self.limits.max_input_bytes:
                    raise JudgeError("JUDGE_INPUT_LIMIT")
                info["correction_code"] = correction_code
            info["input_bytes"] = len(canonical_json(messages))
            if not validated["evidence"]:
                result = {
                    "status": "INSUFFICIENT",
                    "issue_checks": [
                        {"issue_id": i["issue_id"], "evidence_ids": [], "coverage": "none"}
                        for i in validated["query_plan"]["issues"]
                    ],
                    "missing_items": [
                        "Chưa có evidence cho " + i["issue_id"] for i in validated["query_plan"]["issues"]
                    ],
                    "next_queries": [],
                    "usable_evidence_ids": [],
                    "explanation": "Evidence rỗng; chưa có căn cứ để đánh giá các issue.",
                    "error_code": None,
                }
                return validate_output(result, validated)
            stage = "provider"
            # Anthropic's legacy structured default is the three-field draft schema.
            # Never send Judge prompts under that constraint, even through Python API.
            if getattr(self.provider, "structured_output", False):
                schema = getattr(self.provider, "output_schema", None)
                if schema not in (OUTPUT_SCHEMA, anthropic_output_schema()):
                    raise JudgeError("JUDGE_PROVIDER_SCHEMA_MISMATCH")
            info["provider_calls"] = 1
            if prepared_request is None:
                raw = self.provider.generate(deepcopy(messages))
            else:
                if canonical_json(self.provider.prepare_request(messages)) != canonical_json(prepared_request):
                    raise JudgeError("JUDGE_PACK_GENERATION_REQUEST_MISMATCH")
                raw = self.provider.generate_prepared(deepcopy(prepared_request))
            # Only allowlisted metadata, never raw text, prompts, keys, or exception messages.
            if isinstance(raw, GenerationText):
                info["provider"] = {
                    k: deepcopy(v)
                    for k, v in raw.metadata.items()
                    if k
                    in (
                        "requested_model",
                        "returned_model",
                        "usage",
                        "stop_reason",
                        "http_status",
                        "latency_ms",
                        "stream_summary",
                        "api_status",
                        "error_reason",
                        "timeout_kind",
                    )
                }
            stage = "output"
            if not isinstance(raw, str):
                raise JudgeError("INVALID_OUTPUT_SCHEMA")
            if len(raw) > self.limits.max_output_chars:
                raise JudgeError("JUDGE_OUTPUT_LIMIT")
            try:
                parsed = strict_json(raw)
            except (ValueError, RecursionError):
                raise JudgeError("INVALID_OUTPUT_JSON") from None
            from .schemas import accept_generated_output

            result, query_policy = accept_generated_output(parsed, validated)
            if incremental is not None and result["status"] != "ERROR":
                report_only = set(manifest["report_only_evidence_ids"])
                prior = {c["issue_id"]: set(c["evidence_ids"]) for c in payload["previous_assessment"]["issue_checks"]}
                if any(
                    (set(c["evidence_ids"]) & report_only) - prior.get(c["issue_id"], set())
                    for c in result["issue_checks"]
                ):
                    raise JudgeError("JUDGE_INCREMENTAL_UNREAD_REFERENCE")
                from .incremental import retain_unread_accepted

                result, retained = retain_unread_accepted(
                    result, payload["previous_assessment"], manifest, validated
                )
                info["retained_accepted_evidence"] = retained
            if query_policy is not None:
                info["query_proposal_policy"] = query_policy
            info["error_code"] = result["error_code"]
            return result
        except JudgeError as exc:
            if stage == "output":
                info["contract_validation_error"] = exc.code
            if exc.code == "JUDGE_PACK_SCOPE_VIOLATION":
                info["policy_outcome"] = "REJECTED_MODEL_SCOPE_VERDICT;NO_LABEL_REPAIR"
            info["error_code"] = exc.code
            return error_result(exc.code)
        except GenerationError as exc:
            if isinstance(getattr(exc, "metadata", None), dict):
                info["provider"] = {
                    k: deepcopy(v)
                    for k, v in exc.metadata.items()
                    if k
                    in (
                        "requested_model",
                        "returned_model",
                        "usage",
                        "stop_reason",
                        "http_status",
                        "latency_ms",
                        "stream_summary",
                        "api_status",
                        "error_reason",
                        "timeout_kind",
                    )
                }
            # Existing provider codes contain no credentials. No exception text is logged.
            code = (
                exc.code
                if isinstance(exc.code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", exc.code)
                else "PROVIDER_ERROR"
            )
            info["error_code"] = code
            return error_result(code)
        except TimeoutError:
            info["error_code"] = "PROVIDER_TIMEOUT" if stage == "provider" else "JUDGE_INTERNAL_ERROR"
            return error_result(info["error_code"])
        except Exception:
            info["error_code"] = "PROVIDER_ERROR" if stage == "provider" else "JUDGE_INTERNAL_ERROR"
            return error_result(info["error_code"])
        finally:
            info.update(stage=stage, latency_ms=round((perf_counter() - started) * 1000, 3))
            if telemetry is not None:
                telemetry.update(deepcopy(info))

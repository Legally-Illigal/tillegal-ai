"""Pure technical-failure mapping. Never infer meaning from exception messages."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Failure:
    status: int
    code: str
    message: str
    retryable: bool = False
    retry_after: str | None = None


INVALID_REQUEST = Failure(422, "QA_INVALID_REQUEST", "Dữ liệu câu hỏi hoặc lịch sử không hợp lệ.")
BUSY = Failure(503, "QA_SERVICE_BUSY", "Dịch vụ đang bận. Vui lòng thử lại sau.", True, "1")
UNAVAILABLE = Failure(503, "QA_SERVICE_UNAVAILABLE", "Dịch vụ AI chưa sẵn sàng.")
UNAUTHORIZED = Failure(401, "QA_SERVICE_UNAUTHORIZED", "Thông tin xác thực dịch vụ không hợp lệ.")
TIMEOUT = Failure(504, "QA_TIMEOUT", "Quá thời gian xử lý. Lượt kiểm tra chưa hoàn tất.", True)
PROVIDER_UNAVAILABLE = Failure(503, "QA_PROVIDER_UNAVAILABLE", "Dịch vụ model tạm thời không khả dụng.", True, "1")
UPSTREAM_INVALID = Failure(502, "QA_UPSTREAM_INVALID_OUTPUT", "Dữ liệu phản hồi từ dịch vụ AI không hợp lệ.")
UPSTREAM_FAILED = Failure(502, "QA_UPSTREAM_FAILED", "Không thể hoàn tất xử lý với dịch vụ nguồn.")
INTERNAL = Failure(500, "QA_INTERNAL_ERROR", "Có lỗi nội bộ. Không thể hoàn tất yêu cầu.")
DOCUMENT_NOT_FOUND = Failure(
    422, "QA_DOCUMENT_NOT_FOUND", "Chưa tìm thấy văn bản đúng số hiệu, loại và cơ quan được nêu."
)

# Codes are deliberately explicit. Unknown technical failures fail closed as 500.
TIMEOUT_CODES = frozenset(
    {
        "GEMINI_TIMEOUT",
        "GEMINI_MODEL_TIMEOUT",
        "GEMINI_HTTP_408",
        "GEMINI_HTTP_504",
        "PROVIDER_TIMEOUT",
        "QUERY_ANALYSIS_TIMEOUT",
        "QUERY_REFINE_TIMEOUT",
        "SUMMARY_PROVIDER_TIMEOUT",
        "JUDGE_PROVIDER_TIMEOUT",
        "SEARCH_QUERY_TIMEOUT",
        "RETRIEVAL_TIMEOUT",
        "DATABASE_TIMEOUT",
        "DOCUMENT_LOOKUP_TIMEOUT",
        "VERIFY_MODEL_TIMEOUT",
        "VERIFY_DRAFT_DEADLINE",
        "VERIFY_DATABASE_TIMEOUT",
        "VERIFY_EXPANSION_TIMEOUT",
        "VERIFY_EXPANSION_DEADLINE",
        "CONTEXT_PROVIDER_TIMEOUT",
        "QA_TIMEOUT",
    }
)
TRANSIENT_CODES = frozenset(
    {
        "GEMINI_HTTP_429",
        "GEMINI_HTTP_500",
        "GEMINI_HTTP_502",
        "GEMINI_HTTP_503",
        "GEMINI_HTTP_504",
        "GEMINI_RATE_LIMITED",
        "GEMINI_SERVICE_UNAVAILABLE",
        "CONTEXT_PROVIDER_ERROR",
        # Hybrid retrieval cold start: dense/rerank models load on first search
        # after a server restart and can exceed the per-stage timeout once.
        "RERANK_PIPELINE_TIMEOUT",
        "DENSE_EMBED_TIMEOUT",
    }
)
CONFIG_CODES = frozenset(
    {
        "GEMINI_AUTHENTICATION_FAILED",
        "GEMINI_PERMISSION_DENIED",
        "GEMINI_HTTP_401",
        "GEMINI_HTTP_403",
        "GEMINI_MODEL_NOT_FOUND",
        "GEMINI_MODEL_UNAVAILABLE",
        "VERIFY_SEMANTIC_NOT_CONFIGURED",
        "CONTEXT_RESOLVER_NOT_CONFIGURED",
        "SUMMARY_PROVIDER_SCHEMA_MISMATCH",
        "JUDGE_PROVIDER_SCHEMA_MISMATCH",
        "MODE_NOT_CONFIGURED",
        "INDEX_NOT_FOUND",
        "INDEX_NOT_READY",
        "INDEX_EMPTY",
        "INDEX_INCOMPATIBLE",
        "DOCUMENT_LOOKUP_REPOSITORY_UNAVAILABLE",
    }
)
OUTPUT_CODES = frozenset(
    {
        "SUMMARY_INVALID_OUTPUT_REFERENCE",
        "SUMMARY_INVALID_OUTPUT_SCHEMA",
        "SUMMARY_INVALID_OUTPUT_JSON",
        "SUMMARY_MODEL_CITATION_MARKER",
        "SUMMARY_MODEL_SOURCE_URL",
        "SUMMARY_ISSUE_EVIDENCE_MAPPING_MISMATCH",
        "SUMMARY_INVALID_ABSTENTION",
        "SUMMARY_CONTEXT_SCOPE_REQUIRED",
        "SUMMARY_OUTPUT_LIMIT",
        "JUDGE_INVALID_OUTPUT",
        "JUDGE_INVALID_OUTPUT_SCHEMA",
        "JUDGE_INVALID_OUTPUT_JSON",
        "JUDGE_INVALID_OUTPUT_REFERENCE",
        "INVALID_OUTPUT_REFERENCE",
        "INVALID_OUTPUT_JSON",
        "INVALID_OUTPUT_SCHEMA",
        "INVALID_OUTPUT_CONSISTENCY",
        "INVALID_OUTPUT_REPEATED_QUERY",
        "JUDGE_OUTPUT_LIMIT",
        "CONTEXT_OUTPUT_INVALID",
        "QUERY_ANALYSIS_INVALID_RESPONSE",
        "QUERY_REFINE_INVALID_OUTPUT",
        "QUERY_REFINE_INVALID_RESPONSE",
        "GEMINI_INVALID_RESPONSE",
        "GEMINI_INCOMPLETE_RESPONSE",
        "VERIFY_INVALID_SEMANTIC_OUTPUT",
        "VERIFY_QUOTE_WRONG_CONTEXT",
        "VERIFY_QUOTE_NOT_FOUND",
        "VERIFY_QUOTE_AMBIGUOUS",
        "INVALID_REPOSITORY_RESPONSE",
        "INVALID_HITS",
        "INVALID_RANKING",
        "DUPLICATE_HITS",
        "INVALID_CHUNK",
        "CHUNK_IDENTITY_MISMATCH",
        "INVALID_SOURCE",
        "SOURCE_IDENTITY_MISMATCH",
        "INVALID_EFFECTIVE_DATES",
        "CONTENT_HASH_MISMATCH",
        "INVALID_EVIDENCE",
        "INVALID_INDEX_METADATA",
        "DOCUMENT_LOOKUP_CONTRACT_INVALID",
    }
)
UPSTREAM_CODES = frozenset(
    {
        "GEMINI_INVALID_REQUEST",
        "GEMINI_REQUEST_FAILED",
        "GEMINI_HTTP_400",
        "GEMINI_INPUT_TOKEN_LIMIT",
        "QUERY_ANALYSIS_PROVIDER_ERROR",
        "QUERY_REFINE_PROVIDER_ERROR",
        "SUMMARY_PROVIDER_ERROR",
        "JUDGE_PROVIDER_ERROR",
        "PROVIDER_ERROR",
        "VERIFY_SOURCE_UNAVAILABLE",
        "VERIFY_SOURCE_CONTENT_MISSING",
        "SEARCH_NOT_COMPLETE",
        "DOCUMENT_LOOKUP_READ_FAILED",
    }
)
# Size ceilings without a _INPUT_LIMIT/_OUTPUT_LIMIT suffix.
SIZE_LIMIT_CODES = frozenset(
    {
        "MULTI_ROUND_ARCHIVE_LIMIT",
        "MULTI_ROUND_JUDGE_INPUT_LIMIT",
        "VERIFY_INPUT_SIZE_LIMIT",
        "SUMMARY_REQUEST_LIMIT",
    }
)


def failure_for_codes(codes):
    codes = set(codes)
    if "DOCUMENT_LOOKUP_RELEVANT_CONTENT_NOT_FOUND" in codes:
        return Failure(
            422,
            "QA_DOCUMENT_EVIDENCE_MISSING",
            "Đã tìm thấy văn bản nhưng chưa tìm được đoạn đủ liên quan để trả lời mục tiêu yêu cầu.",
        )
    # Size ceilings are definitive (not transient, not a bug): tell the user how
    # to proceed instead of a generic 500/502.
    size_limit_codes = {
        code
        for code in codes
        if code.endswith("_INPUT_LIMIT") or code.endswith("_OUTPUT_LIMIT") or code in SIZE_LIMIT_CODES
    }
    if size_limit_codes:
        return Failure(
            422,
            "QA_INPUT_TOO_LARGE",
            "Hội thoại hoặc dữ kiện tra cứu quá lớn so với giới hạn xử lý. "
            "Vui lòng bắt đầu cuộc trò chuyện mới hoặc đặt câu hỏi ngắn gọn hơn.",
        )
    # Root failures outrank wrapper markers such as VERIFY_PARTIAL and skipped claims.
    if "MODEL_BUSY" in codes:
        # Local CPU model contention is transient: ask the caller to retry
        # instead of surfacing an internal error.
        return BUSY
    if codes & TIMEOUT_CODES:
        return TIMEOUT
    if codes & CONFIG_CODES:
        return UNAVAILABLE
    if "DOCUMENT_LOOKUP_NOT_FOUND" in codes:
        return DOCUMENT_NOT_FOUND
    if any(code.startswith("DATABASE_") for code in codes):
        return Failure(503, "QA_DATA_SERVICE_UNAVAILABLE", "Dịch vụ dữ liệu tạm thời không khả dụng.", True, "1")
    if codes & OUTPUT_CODES:
        return UPSTREAM_INVALID
    if (
        codes
        & {
            "GEMINI_BUDGET_EXHAUSTED",
            "VERIFY_BUDGET_EXHAUSTED",
            "VERIFY_EXPANSION_CALL_BUDGET",
            "GEMINI_USAGE_CAP_VIOLATION_STOP",
            "GEMINI_REPEATED_FAILURE_STOP",
        }
        and not codes & TRANSIENT_CODES
    ):
        return UNAVAILABLE
    if codes & TRANSIENT_CODES:
        return PROVIDER_UNAVAILABLE
    if "CONTEXT_INPUT_INVALID" in codes or "QUERY_INPUT_INVALID" in codes:
        return INVALID_REQUEST
    if codes & UPSTREAM_CODES:
        return UPSTREAM_FAILED
    return INTERNAL


def workflow_failure(output):
    """Read only typed failure fields in the CURRENT output, not historic failed attempts."""
    if output.workflow_status != "ERROR":
        return None
    codes = list(output.errors)
    for telemetry in (getattr(output, "query_diagnostics", None), getattr(output, "summary_telemetry", None)):
        if isinstance(telemetry, dict):
            codes.extend(telemetry.get(k) for k in ("code", "error_code", "provider_code"))
    summary = getattr(output, "summary_output", None)
    if summary and summary.get("error"):
        codes.append(summary["error"].get("code"))
    carrier = getattr(output, "judge_carrier", None)
    if carrier and carrier["judge_result"]["status"] == "ERROR":
        codes.append(carrier["judge_result"].get("error_code"))
    report = getattr(output, "verification_report", None)
    if report and report["run_status"] in {"PARTIAL", "ERROR"}:
        codes.extend(e.get("code") for e in report.get("errors", []))
    return failure_for_codes(c for c in codes if isinstance(c, str))


class ConsultationExecutionError(RuntimeError):
    def __init__(self, failure, *, run_id=None):
        self.failure = failure
        self.run_id = run_id
        super().__init__(failure.code)

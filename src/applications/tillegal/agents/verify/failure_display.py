"""User-facing execution diagnostics; never change verification verdicts."""

from .recovery_policy import TRANSIENT


def failure_message(claim):
    if claim.get("content_supported") is not None:
        return None
    codes = {e["code"] for e in claim.get("errors", [])}
    if "VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS" in codes:
        return "chưa được kiểm tra vì lượt Verify dừng sau các lỗi liên tiếp."
    if codes & TRANSIENT:
        return "dịch vụ kiểm chứng tạm lỗi; chưa đánh giá được mức hỗ trợ của nguồn."
    if "VERIFY_BUDGET_EXHAUSTED" in codes:
        return "chưa được kiểm tra vì đã hết ngân sách kiểm chứng."
    if codes:
        return "chưa đánh giá được do lỗi kỹ thuật trong quá trình kiểm chứng."
    return None

# Live E2E thật

**live-case1**: `ERROR`, stop `search_failed`, Verify `None/None`. Trace span 0.522s. Nodes: resolve_context_bypassed → query → search → accumulate → finalize. Errors: ['EXACT_LOOKUP_SOURCE_UNRESOLVED']

**live-case1-canonical-authority**: `COMPLETED`, stop `judge_sufficient`, Verify `COMPLETE/UNVERIFIED`. Trace span 9.055s. Nodes: resolve_context_bypassed → query → search → accumulate → judge → summary → verify → recovery_stop → finalize. Errors: []

**live-case2**: `COMPLETED`, stop `search_budget_exhausted`, Verify `COMPLETE/UNVERIFIED`. Trace span 59.55s. Nodes: resolve_context_bypassed → query → search → accumulate → judge → refine → search → accumulate → judge → summary → verify → recovery_stop → finalize. Errors: []

**live-case3**: `ERROR`, stop `judge_error`, Verify `None/None`. Trace span 23.147s. Nodes: resolve_context_bypassed → query → search → accumulate → judge → refine → search → accumulate → judge → finalize. Errors: ['GEMINI_INPUT_TOKEN_LIMIT']

Case1 authority chuẩn: câu trả lời đầy đủ về căn cứ khoản2 Điều8, exact source/citation đúng,1 claim SUPPORTED, quote RESOLVED, Verify COMPLETE/UNVERIFIED; recovery NO_SUPPORTED_RECOVERY_ACTION. Case1 ban đầu dùng authority rút gọn Hà Nội bị fail-closed, đã giữ trace; dùng tên issuing-authority đã kiểm tra thay vì nới matching.

Case2: hai vòng Search,2 Judge,1 Refine; Judge vẫn thiếu điều kiện khoản1. Summary chỉ trả50% Điểm a Khoản2 Điều7 kèm giới hạn, không lấy100% của Điều6 làm câu trả lời. Verify COMPLETE/UNVERIFIED. Không ép Judge sufficient.

Case3 hiệu lực: Query/Search/Refine hoạt động; Judge lần2 countTokens vượt max_input_tokens8000 nên bị GEMINI_INPUT_TOKEN_LIMIT trước generation đó. Không cắt evidence, không tự nâng context limit, không fake final answer. Đây là ca chưa hoàn tất, không suy ra lỗi Verify.

Task ledger: 12 generations, 30217 input + 4506 output tokens; max20. Tất cả generation đã gửi HTTP200; failed preflight không phải generation. Paid-rate estimate $0.020330 trong ledger không phải bill Free Tier. Không bật billing.


## Cập nhật final acceptance

Judge application budget đã sửa10240 sau đo saved request8203 tokens; không còn là giới hạn provider8000. API reportedValidity đã sửa đường truyền từ bound temporal metadata. Ba rechecks mới chưa đạt full live hiệu lực (Query invalid citation, rồi provider503). Ledger hiện16/20; không tự gọi lại/reset khi provider liên tiếp503. Xem11_FINAL_ACCEPTANCE.md; các kết quả12/20 và Case3 token-limit ở trên là lịch sử, không phải trạng thái cuối.

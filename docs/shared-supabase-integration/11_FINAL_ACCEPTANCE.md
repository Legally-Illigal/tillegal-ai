# Final acceptance — integration review

**CODE_READY_FOR_REVIEW; LIVE_VALIDITY_ACCEPTANCE_BLOCKED**. Người dùng đã cho phép commit/push và tạo PR; không merge. Hai full live Case1/2 cũ giữ nguyên bằng chứng; chưa có full live hiệu lực mới hoàn tất.

## Token diagnosis

Saved Judge round2 request:8203 tokens, application cap8000; provider model metadata inputTokenLimit1048576. Free countTokens only, không generation cho diagnosis. System1265, QueryPlan117, evidence content1827, metadata3209, previous-round context2033 tokens khi đếm riêng; component counts không additive. Carrier nguyên bản không được gửi vào Judge; validated Judge input được serialize. Full request còn schema/framing. Xem judge_token_distribution.json và count_saved_judge.py.

Giữ nguyên prompt, schema, evidence và binding; không packing/truncation. OrchestratorSettings.judge_input_token_limit mặc định10240, cấu hình ORCHESTRATOR_JUDGE_INPUT_TOKEN_LIMIT trong range8000–16000. BudgetedGeminiCompletion trần an toàn16000; các stage khác vẫn giữ8000, Verify4000. countTokens, reserve và usage guards giữ nguyên. Saved payload equality regression và mocked transport chứng minh8203 bị chặn ở8000, được chấp nhận ở10240; không gọi model trong regression này.

## Metadata/API repair

Phát hiện Summary citation không có effect_status_reported; projection cũ vì thế trả reported source UNKNOWN dù bound temporal report có ACTIVE. citation_reported_validity nay lấy code-owned bound assessment theo citation ID, fallback raw source attributes khi thiếu report; không lấy từ LLM claim. Không thay Summary schema hoặc carrier. Case1/2 offline replay API projection mới ở api_projection_acceptance.json: source_reported_status ACTIVE, independently_verified=false, validityStatus unknown.

Tests cover reported active/expired/partial, future start, missing end, historical date, conflict/missing provenance và proof gating. Metadata lacking observed_on/timeline vẫn không đủ xác định historical validity; không tự tạo observation date hoặc legal proof.

## Live attempts mới

1. Case3 nguyên bản: Query model đổi QĐ thành QD trong issue; citation guard từ chối QUERY_ANALYSIS_INVALID_RESPONSE. Raw response được giữ trong ledger; không sửa/nới Query guard.
2. Câu tương đương: Query/Search pass, Judge nhận GEMINI_HTTP_503.
3. Lượt bounded cuối (1 Search round,0 retries/recovery): Query nhận provider503. Dừng gọi API sau đó. Không che output lỗi bằng replay/mock.

Ledger cũ được giữ:16/20 generations; còn4 theo cap nhưng không dùng tiếp khi provider liên tiếp503. Không reset ledger. Không có full live status-QA success để nghiệm thu. Đây là blocker ngoài token-budget fix; thông báo khi provider ổn định để tiếp tục trong quyền/hạn mức còn lại.

## Kiểm thử và review checklist

- [x] Saved input diagnosis, source model context capability và bounded app limit.
- [x] Offline budget boundary + metadata/API regressions.
- [x] Previous full1461-pass evidence giữ nguyên; focused acceptance172 tests pass, focused cuối28 tests pass (các tập overlap, không cộng thành unique total).
- [x] Không sửa Supabase/deploy migration/đổi provider/reset ledger/push/merge.
- [ ] Full live câu hỏi hiệu lực hoàn tất qua Summary/Verify.
- [x] Người dùng đã chấp thuận commit/push; review và merge vẫn do lead quyết định.

## Xem bằng chứng, không gọi model

```powershell
Set-Location 'D:\DOWNLOAD\tillegal-main-final-integration'
code 'docs/shared-supabase-integration/_evidence/judge_token_distribution.json'
code 'docs/shared-supabase-integration/_evidence/final_acceptance.json'
code 'docs/shared-supabase-integration/_evidence/live-case1-canonical-authority/multi-d3969e6c04cb42bf9740c576e94a5602/api_projection_acceptance.json'
git diff --stat
git diff -- src/core/config.py src/framework/llm/providers/gemini_budgeted.py src/applications/tillegal/runtime_profile.py src/applications/tillegal/agents/verify/temporal.py src/application/services/chat_service.py
```

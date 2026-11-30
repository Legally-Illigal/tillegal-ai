# Mốc 7A: Verify sau Summary

Verify source: origin/feature/verify-agent-integration @ f2de35414b6dc1ae182876717f69407f8bb5c5e0.
Orchestrator baseline: 9f0a2ea (step 6 / runtime), branch feature/query-summary-orchestrator.

## Luồng và policy

Giữ loop Query → Search → Accumulate → Judge, thiếu thì Refine theo budget bước 6.
Sau Summary thành công, nếu inject verify_agent: Verify → Finalize. Không có
Search/Refine/revision/Faith-Search sau Verify. Summary ERROR bỏ qua Verify;
abstain đi qua intake và trả SKIPPED, không gọi semantic provider.

Module Verify được port chọn lọc cùng budgeted Gemini provider, read-only source
reader và tests. Không merge adapter Summary một lượt cũ hoặc acceptance ledger.
Dispatcher restore_judge_carrier giữ cả native SearchState và multi-round-v1.
Accessor canonical_plan trả plan gốc đã validate cho facts/application.
Summary/citation/display_response giữ nguyên để binding không đổi.

## API / schema

create_multi_round_workflow(..., verify_agent=VerifyAgent(...)) bật Verify;
không inject thì behavior cũ NOT_RUN. Cấu hình sai không được silently skip.
Live Verify cần allow_live=True và safeguards provider/reader gốc.
Graph mới trả schema verified-workflow-v1; graph cũ multi-round-workflow-v1.
Các trường bổ sung optional khi disabled: verification_report, verify_telemetry,
verify_binding. verification_status là trạng thái thực thi NOT_RUN/COMPLETE/
PARTIAL/ERROR/SKIPPED, không phải nhãn pháp lý. Report overall_status và từng
claim giữ VERIFIED/INVALID/UNVERIFIED/UNAVAILABLE/INSUFFICIENT_EVIDENCE riêng.
COMPLETE + UNVERIFIED là kết quả thực thi hợp lệ, không phải lỗi kỹ thuật.
PARTIAL/ERROR khiến workflow_status ERROR nhưng vẫn trả draft và report.
stop_reason giữ lý do dừng tìm trước Summary; nguyên nhân Verify ở report/errors.

Finalize validate report schema, claim IDs, request/date/draft version và typed
hash binding đúng Summary/carrier. whole_response_verified=false được giữ nguyên.
Metadata unknown/null không được nâng thành verified. Draft đầu tiên version 1;
chưa có draft revision. Render Summary nguyên vẹn rồi thêm phần Kết quả kiểm chứng.

## Runtime

Verify sync chạy qua to_thread, agent/context builder/reader state được tách theo
request. Dùng deadline chung; Verify draft timeout bị chặn bởi remaining time.
Provider live native HTTP có timeout và ledger giới hạn, không có retry ngầm.
Nếu thời gian còn lại không đủ cho provider call, Verify trả giới hạn/lỗi deadline.
Gemini semantic provider có owner-loop bridge để không tạo loop riêng khi chạy
trong Orchestrator. Khi cancel, graph không nhận kết quả muộn; worker hiện hành
có thể tiếp tục đến I/O timeout, cancellation guard chặn semantic attempt tiếp.
Không hứa hủy được request sync đang chạy.

## Offline

python -m scripts.run_multiround --with-verify
python -m examples.orchestrator_verify_offline

Fixture dùng graph thật, hai Search rounds và semantic response synthetic.
Kết quả mong đợi COMPLETED / COMPLETE / UNVERIFIED (các legal gates còn unknown).
Đây không phải đánh giá chất lượng pháp lý.

## Online opt-in

python -m scripts.run_multiround --with-verify --allow-live --as-of-date 2026-11-29 --question "Câu hỏi"

Cần GOOGLE_API_KEY, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY qua .env hiện có.
VERIFY_GEMINI_MODEL override model Verify; mặc định dùng model Query.
Native Verify provider chỉ nhận model nằm trong allowlist rates của implementation;
unknown model bị chặn thay vì giả định chi phí. Per-run verify/budget.json giới hạn
20 attempts / 0.50 USD (Verify only; Query/Judge/Summary dùng cấu hình bước 6).
Mặc định Verify đọc citation content đã bind, chưa đọc mở rộng database.
Thêm --verify-resolve-source yêu cầu DATABASE_URL, reader read-only có timeout.
Không đọc URL hoặc xác minh authority chỉ vì URL tồn tại; unknown tiếp tục unknown.

## Artifacts

Giữ audit events từng round/stage/attempt; bổ sung verify/input.json, report.json,
telemetry.json, output.json, display.txt, telemetry.json toàn run và run.log.
Ledger không ghi raw prompts/responses mặc định. Không commit tmp/.env/live logs.
Bản đọc là projection riêng, không sửa Summary đã bind.

## Kiểm tra và giới hạn

Tests nguồn native/binding/semantic/policy được giữ; tests dispatch demo tuần tự
cũ được thay bằng CLI Orchestrator mới, không port implementation nối tay năm agent.
Tests 7A kiểm tra rounds, limited draft, canonical facts, report tamper,
concurrency, interruption và disabled compatibility. Chưa có nhánh khắc phục 7B.
Online chỉ được chạy sau offline pass và được phép gửi câu hỏi/corpus sang Gemini.

## Kết quả kiểm tra bàn giao

- Regression offline: tests/graph + tests/unit/applications/tillegal pass (1.005
  tests trước ba case bổ sung application/INVALID/config; case bổ sung chạy riêng).
- Ruff check và format: pass cho files mới/sửa thuộc mốc này.
- CLI fixture hai rounds chạy COMPLETE với overall UNVERIFIED và lưu artifacts.
- Chưa xác nhận lại live; kết quả fixture không thay thế live acceptance.
- Không chạy static type checker; mypy không có trong runtime hiện tại.


## Sửa integrity và telemetry sau review 7A

Report được đối chiếu nguyên văn claim và citation set/projection của Summary đã
bind, nguồn/context/quote, dimensions, attribution, nhãn pair/claim/overall và
run_status/errors. SKIPPED chỉ hợp lệ với abstention. Policy v1 không có resolver
proof độc lập cho authority/version/temporal/applicability: report không được tự
nâng các gates này bằng cách sửa outcome/proof IDs. Validation kiểm tra consistency
và provenance cấu trúc, không thay thế đánh giá ngữ nghĩa hoặc chữ ký xác thực report.

Mỗi lần Verify có verification_id ngẫu nhiên riêng; attempt được tag bằng
request_id + verification_id + claim_id trong ledger. Scope dùng ContextVar được
truyền qua worker/owner loop, luôn reset khi thoát/khi lỗi. Report chỉ lọc entries
thuộc scope của mình để đếm và lấy model/usage/cost/latency; không dùng chênh lệch
tổng ledger hay entry cuối toàn cục. Scope không được gửi vào prompt/HTTP headers.
Các entries lịch sử không có scope không được suy đoán là của request hiện tại.
Global budget vẫn là giới hạn dùng chung của ledger; scope không tự tăng budget.
Tests concurrency dùng ledger thật và provider fixture, gồm hai lần chạy cùng
request ID và lỗi semantic sau khi attempt đã reserve.

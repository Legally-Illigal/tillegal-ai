# Pipeline đến Verify và recovery hữu hạn

Branch: feature/query-summary-orchestrator. Faith-Search đã được gỡ sau mốc 7B.
Không tự tìm hoặc thay citation khi nguồn unavailable. Không có memory/cache mới.

## Luồng thực tế

```text
Query → Search → Accumulate → Judge
  ├─ INSUFFICIENT, còn budget → Refine → Search
  └─ Summary → Verify → recover
       ├─ cần sửa nội dung → Summary revision → Verify
       ├─ thiếu context tìm được → plan → Search → Accumulate → Judge
       │    → rebind draft/carrier → chọn context đủ điều kiện → Verify
       ├─ lỗi transient thuộc allowlist → retry Verify trên cùng snapshot
       └─ đủ / không hỗ trợ / hết budget / nguồn unavailable → Finalize
```

Clarification không Search. Search FAILED/PARTIAL không được coi COMPLETE.
Các entrypoints một lượt và multi-round không bật Verify/recovery ngầm.
Không đổi core Query, Search, Judge, Summary hoặc điều kiện VERIFIED.

## Bật qua CLI/Python

Fixture không cần key hoặc dịch vụ thật:

```powershell
python -B -m scripts.run_multiround --with-verify
python -B -m scripts.run_multiround --with-verify --repair-mode
python -B -m scripts.run_multiround --with-verify --repair-mode --expand-verify-context
python -B -m examples.orchestrator_recovery_offline --scenario revision
python -B -m examples.orchestrator_recovery_offline --scenario evidence
python -B -m examples.orchestrator_recovery_offline --scenario retry
python -B -m examples.orchestrator_recovery_offline --scenario no_action
python -B -m examples.orchestrator_recovery_offline --scenario source_unavailable
```

CLI live vẫn yêu cầu --allow-live, --question, --as-of-date; không thử live khi
gỡ Faith-Search. --verify-resolve-source là đọc đúng nguồn trong database, không
phải tìm nguồn thay thế. --max-source-repairs đã bỏ: argparse từ chối trước I/O.
Các scenario source_candidate/source_unresolved đã bỏ; dùng source_unavailable.

Python giữ create_multi_round_workflow(..., verify_agent=agent,
recovery_config=RecoveryConfig(...), search_planner=VerifySearchPlanner(...)).
Không có recovery_config thì hành vi một pass Verify giữ nguyên.
VerifySearchPlanner chỉ lập kế hoạch SEARCH_MORE, không tự Search.

## Ba thao tác khác nhau

- Search bổ sung: tìm evidence cho gaps cụ thể, giữ nguyên câu hỏi/issues.
- Context expansion: chọn evidence cùng nguồn/snapshot có liên kết cấu trúc hợp lệ
  và/hoặc CitationReader đọc thêm đúng nguồn trích dẫn. Không đổi citation.
- Thay nguồn Faith-Search: đã bỏ hoàn toàn khỏi runtime.

Expanded assessment vẫn tách khỏi citation-only assessment; hỗ trợ từ context mới
không nâng nhãn citation gốc. EXPANDED_SUPPORT_CITATION_ATTRIBUTION_UNRESOLVED
dừng rõ nếu context hỗ trợ nhưng citation gốc chưa giải quyết attribution.
Không có context mới đủ điều kiện → NO_NEW_ELIGIBLE_VERIFY_CONTEXT.

## Nguồn unavailable

VERIFY_SOURCE_UNAVAILABLE hoặc claim UNAVAILABLE → STOP với
SOURCE_UNAVAILABLE_NO_REPLACEMENT. Không gọi planner, Search bổ sung, revision
hoặc retry để thay nguồn. Lỗi execution khác vẫn theo phân loại lỗi hiện có.
Giữ draft/citation/carrier/report cuối, nhãn kiểm chứng và history để audit.
Report PARTIAL/ERROR tiếp tục khiến workflow ERROR, không giả COMPLETED/VERIFIED.
Output limitations và phần hiển thị nêu không truy cập được nguồn và không thể
xác nhận phần nội dung phụ thuộc nguồn đó. Không sửa bound Summary để thêm nhãn.

## Budgets, deadline và stop

RecoveryConfig mặc định: max_draft_revisions=1, max_post_verify_searches=1,
max_verify_retries=1, max_recovery_steps=8. Các budget thao tác nhận integer 0..3,
max_recovery_steps nhận 1..32; không nhận bool/fields lạ.
Tổng Search mặc định 3 rounds cho cả trước/sau Verify, không reset.
Một round chứa nhiều subqueries; provider attempts/retries là đơn vị khác.
Counters còn: proposals, revision_attempts/revisions_created,
post_search_attempts/post_search_completed, verify_passes/verify_retries.
Không còn budget/counters/history kind riêng cho nguồn thay thế.

Retry allowlist: GEMINI_RATE_LIMITED, GEMINI_SERVICE_UNAVAILABLE,
GEMINI_HTTP_429, GEMINI_HTTP_503. Chỉ retry attempt đã kết thúc; auth, timeout,
schema, binding không retry. Dùng deadline/cancellation/lifecycle hiện có,
không reset deadline, không chạy thêm attempt sau cancel hoặc kết quả muộn.

Không có query mới → NO_NEW_RECOVERY_QUERY; không có payload/association mới
→ NO_NEW_RECOVERY_CONTEXT. Các stop khác giữ DRAFT_REVISION_BUDGET,
POST_VERIFY_SEARCH_BUDGET, TOTAL_SEARCH_BUDGET, VERIFY_RETRY_BUDGET,
RECOVERY_STEP_BUDGET, REVISION_NO_CHANGE và các lỗi contract/execution hiện có.
Explanation thay đổi không phải tiến triển. Không ép mọi report thành VERIFIED.

## Schema, binding và compatibility

Recovery output mới: recovery-workflow-v2, vì đã bỏ fields nguồn thay thế.
MultiRoundOutput từ chối recovery-workflow-v1 bằng RECOVERY_V1_UNSUPPORTED;
artifact lịch sử vẫn giữ trên đĩa, cần reader thuộc phiên bản cũ để đọc.
Không tự migrate/replay hoặc kích hoạt lại hành vi cũ.
Config/counters chứa fields đã bỏ bị extra_forbidden; history chỉ nhận draft/revision.
multi-round-workflow-v1 và verified-workflow-v1 không đổi.
Summary schema/version và Verify report schemas không đổi trong lần gỡ này.

Revision nội dung tạo draft version mới và report binding mới. Evidence-only
refresh giữ text/citations/version, thay carrier/context binding và Verify lại.
Không dùng report cũ cho snapshot mới. History lưu từng bound snapshot, telemetry,
provenance; envelope đối chiếu counters, history và native rounds của chính run.
Search thất bại vẫn giữ attempted outcomes/archive; không gắn report cũ vào carrier mới.

CLI giữ display.txt, output.json, stage/round/attempt logs và recovery/01,02,...
Không có source-candidate artifacts. Telemetry request/claim scopes từ commit
c1d57a6 và accumulated-context capability từ 2b2c138 được giữ nguyên.

## Kiểm thử và giới hạn

Dùng pytest tests -q -p no:cacheprovider và ruff check/format --check.
Fixture dùng graph thật với fake provider/reader; không chứng minh chất lượng
ngữ nghĩa/pháp lý hoặc khả năng dịch vụ live. Không có resolver nguồn thay thế,
không suy ra authority/legal version/temporal validity từ URL hay UUID.
Không chạy model/API/database live khi triển khai thay đổi này.

## Kết quả kiểm tra khi gỡ Faith-Search

- Regression rộng: `python -B -m pytest tests -q -p no:cacheprovider`:
  1.218 passed, 1 failed ở
  `test_verify_interruption_no_late_finalization[False]`. Deadline 0,3 giây hết
  trước khi vào Verify (`started` chưa set). Đúng failure này đã được ghi trong
  tài liệu của HEAD baseline 2b2c138; không sửa test hoặc timeout ngoài phạm vi.
- Trên code cuối: ba modules test_recovery_boundaries, test_recovery_cli,
  test_recovery_workflow cùng ca timeout trên: 55 passed. Bao gồm policy dừng
  unavailable dù kèm lỗi transient, không gọi Search thay nguồn, schema/counters
  cũ bị từ chối, CLI artifact/display và các nhánh revision/evidence/retry.
- Ruff check toàn repo pass; format --check cho 10 file Python thay đổi pass;
  git diff --check pass.
- Fixture CLI thực tế với --with-verify --repair-mode --expand-verify-context:
  COMPLETED, 2 Search rounds, expanded context hỗ trợ nội dung nhưng không nâng
  nhãn citation gốc; dừng EXPANDED_SUPPORT_CITATION_ATTRIBUTION_UNRESOLVED.
- Không gọi live; không chạy static type checker. Fixture không xác nhận chất
  lượng pháp lý. Kết quả full suite không được báo là toàn bộ xanh.
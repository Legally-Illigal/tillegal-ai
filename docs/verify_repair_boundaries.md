# Verify recovery boundaries sau khi gỡ Faith-Search

propose_recovery(report) là policy thuần: REVISE_DRAFT, SEARCH_MORE,
RETRY_VERIFY hoặc STOP. Caller kiểm tra report binding trước khi route.
Không còn REPAIR_SOURCE, thay nguồn/citation hoặc candidate-source draft.

VERIFY_SOURCE_UNAVAILABLE hoặc claim UNAVAILABLE dừng với
SOURCE_UNAVAILABLE_NO_REPLACEMENT, giữ nguyên draft/citation/report và hiển thị
giới hạn. Không tự chuyển thành Search/revision/retry. Lỗi auth/schema/integrity
khác dừng; transient rate-limit/service-unavailable đã kết thúc mới retry.
Timeout không retry vì sync request cũ có thể vẫn đang chạy.

Unknown authority/version/temporal không tự kích hoạt Search. Thiếu dữ kiện cá nhân
không được Search để suy diễn. Concrete searchable semantic gaps mới SEARCH_MORE.

VerifySearchPlanner nhận Verify feedback thật, reuse QueryPlan/Search contract,
normalize/dedup executed history, kiểm tra canonical context/issue scope.
Planner không tự thực thi Search. Graph Search → Accumulate → Judge thật trước khi
rebind carrier và Verify. repair_search.py vẫn giữ cho chức năng này.

CitationReader đọc thêm đúng nguồn và accumulated context expansion được giữ.
Context bổ sung không tự đổi citation hoặc nâng legal gates. Xem
verify_accumulated_context.md và orchestrator_recovery_7b.md.

Recovery envelope v2 từ chối artifact v1 tường minh; config/counters nguồn thay thế
đã bỏ bị validation từ chối. Entry một lượt và verified-workflow-v1 không đổi.
Fixtures kiểm tra hành vi routing/binding, không phải chứng cứ pháp lý.

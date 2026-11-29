# Mốc 7B — bounded post-Verify recovery

Baseline: cb2c8f9, feature/query-summary-orchestrator. PDF là hướng thiết kế;
capabilities được xác định từ code. Không có conversation memory hoặc cache mới.

## Bật rõ ràng

Giữ CLI cũ một Verify pass:

    python -m scripts.run_multiround --with-verify

Fixture 7B: hai vòng Search, draft v1, Verify không hỗ trợ nội dung, revision v2,
Verify lại rồi dừng vì legal gates unknown:

    python -m scripts.run_multiround --with-verify --repair-mode
    python -m examples.orchestrator_recovery_offline

Python: create_multi_round_workflow(..., verify_agent=agent,
recovery_config=RecoveryConfig(...), search_planner=VerifySearchPlanner(...)).
Không có recovery_config thì 7A không đổi. Recovery bắt buộc có Verify.
CLI live vẫn cần --allow-live + --question + --as-of-date; không có lời gọi live
nào được chạy khi triển khai/kiểm tra 7B. --repair-mode là opt-in bổ sung cho số
calls tăng thêm. Không đọc/in .env hoặc secret trong quá trình triển khai.

## Graph thực tế

Giữ loop trước Verify của bước 6. Sau Verify:

    Verify → recover (pure policy + capabilities + budgets)
      ├─ revise_draft → Verify
      ├─ post_verify_search → plan → Search → Accumulate
      │    → Judge (evidence toàn câu hỏi đã đổi)
      │    → rebind draft/context → Verify
      ├─ source candidate (trong post_verify_search) → Verify candidate
      │    → chỉ nhận nếu report bound VERIFIED; còn lại khôi phục snapshot gốc
      ├─ verify_retry → Verify (cùng snapshot)
      └─ Finalize

Không gọi Judge cho retry hoặc revision chỉ đổi draft. Search bổ sung thay đổi
whole evidence bundle nên gọi Judge thật; không dựng Judge result giả từ Verify.
Search/accumulate dùng node/service/contract hiện có. Helper proposal/Faith-Search
không tự thực thi retrieval hoặc URL fetch.

## Policy và capability

Policy ưu tiên lỗi execution không retry được, transient allowlist, nguồn thật sự
unavailable, concrete semantic context gaps, revision nội dung, rồi STOP.
Không route từ overall_status đơn thuần. Metadata/authority/legal-version unknown
không tự tạo Search; facts/applicability chưa biết không được suy diễn.
Transient allowlist chỉ gồm rate-limit/service-unavailable đã kết thúc. Auth,
schema/binding, timeout không retry. Source unavailable phải có report/error code
rõ từ reader đã cấu hình, không suy ra từ việc URL tồn tại hoặc metadata thiếu.

Source repair hỗ trợ một citation mỗi thao tác. Candidate phải khớp source ID,
snapshot và structural locators trong carrier đã validate. Không đủ dữ liệu thì
STOP/UNRESOLVED trước Search. Reader hiện tại chưa tự xác lập URL reachability;
muốn nhánh này phải inject reader bounded đưa ra trạng thái unavailable tường minh.
Native chunks chưa có authority/version/temporal proof resolver, nên không thể
chế tạo candidate VERIFIED. Nhánh thành công bị chặn hợp lệ khi thiếu legal gates;
fixture chứng minh candidate phải qua Verify rồi giữ citation gốc khi chưa đạt.

Tìm nguồn khác không tự thay citation cũ. Search thêm chỉ làm mới archive/carrier;
draft giữ nguyên text và references, Verify reader có thể resolve thêm context
đúng nguồn nếu được cấu hình. Evidence khác nguồn là proposal trong archive,
không phải căn cứ mới âm thầm cho citation. Với reader chỉ dùng cached citation,
Search thêm có thể không cải thiện report; budget/no-progress sẽ dừng hữu hạn.

## Version / binding / history

Summary schema 2/version 1 giữ nguyên. Revision schema 3/version n+1; ID Cn_i/Rn_i
được cấp lại cho cả bản mới, không âm thầm đổi ý nghĩa một ID. Untargeted units
phải giữ nguyên text, issue associations và cited evidence. Không đổi/loại report cũ.
Revision READY chỉ là candidate; NO_CHANGE/ERROR không publish version mới.
Snapshot version >1 replay được; generation phải qua revision entrypoint.

Mọi pass kiểm tra exact draft/carrier/policy/codec binding. Evidence-only rebind
không tăng draft version nếu text/citation không đổi; carrier hash đổi, report cũ
không còn được dùng cho snapshot mới. History giữ nguyên summary/carrier/report
và telemetry từng Verify pass. Candidate source chưa đạt bị giữ riêng trong history
(kind=source_candidate), current snapshot khôi phục đúng bản gốc đã bind.

Output recovery-workflow-v1 thêm recovery_info với config, counters, stop_reason,
history. stop_reason cũ của envelope vẫn là lý do dừng tìm trước Summary.
recovery_info.stop_reason là lý do dừng khắc phục. Finalize kiểm tra history và
current binding, counters, provenance prefix của chính run. Khi Search/candidate
thất bại, archive vẫn chứa attempted rounds nhưng current report có thể thuộc
snapshot trước đó; không gắn report cũ vào draft/carrier mới.

## Budget / counters

Mặc định max_draft_revisions=1, max_source_repairs=1,
max_post_verify_searches=1, max_verify_retries=1, max_recovery_steps=8.
CLI có --max-draft-revisions, --max-source-repairs,
--max-post-verify-searches, --max-verify-retries.
Tổng Search rounds của workflow vẫn mặc định 3, gồm trước và sau Verify/Faith-Search.
Không đếm subquery thành round. Không reset retry/budget ở node tiếp theo.
Proposal, revision attempted/created, source attempted/candidate/accepted,
post-search attempted/completed và verify passes/retries đếm riêng.
NO_NEW_PLAN vẫn tốn một proposal/attempt nhưng không tốn Search round.
Search lỗi có outcome vẫn lưu round. Timeout trước outcome không tạo round giả.
Không có resolver tool calls ẩn; reader Verify giữ các limits bounded 7A hiện có.

Một deadline chung, check cancellation trước attempt. Không retry timeout có thể
còn sync request đang chạy. Worker muộn không ghi state hoặc tạo bước tiếp.
Recursion limit chỉ là hàng rào phụ. Semantic Verify attempts tiếp tục dùng scope
request/verification/claim từ sửa 7A. Revision dùng operation ID riêng và scope
__draft_revision__, kèm target_claim_ids; không giả usage/cost.

## No-progress / lỗi

Exact same units → REVISION_NO_CHANGE, giữ version cũ. Không còn query mới,
không có payload/association mới, không có candidate, hết budget hoặc capability
không có → STOP rõ lý do. Explanation khác nhau không phải tiến triển.
Revision lỗi/plan invalid/Search partial là lỗi kỹ thuật; giữ snapshot cũ để audit.
Các kết luận pháp lý INVALID/UNVERIFIED không tự là lỗi execution. Hết budget
không biến thành VERIFIED. Không sửa display_response cũ để thay nhãn kiểm chứng.

## Artifacts / kiểm tra

Giữ logs theo stage/round/attempt hiện có; thêm recovery/summary.json và
recovery/01,02,... chứa summary, carrier, report, binding, telemetry và kind.
Không ghi đè history. output.json chứa current snapshot và history; display.txt
thêm phần khắc phục riêng. Không commit tmp/live artifacts hoặc PDF.

Tests gồm revision/version/binding, policy/planner/source boundaries, graph thật,
budget chung, retry/no-change, source candidate Verify-before-apply, partial Search,
concurrency, timeout/cancellation và CLI opt-in/compatibility. Fixture pass không
chứng minh chất lượng pháp lý. Không thử live trong mốc này.

## Prerequisites 7A của các commit 7B

Các sửa 7A được bàn giao trong commit bổ sung sau 7B:
- verify/report_validation.py; verify/integration.py; verify/agent.py;
- framework/llm/attempt_scope.py; gemini_budgeted.py;
- tests/graph/test_verify_report_and_scope.py; docs/verify_orchestrator_7a.md.

7B dùng validation/ownership ở trên. Checkout cần bao gồm commit bổ sung các
prerequisites 7A, không chỉ dừng ở các commit 7B. Baseline trước khi sửa có
2 failures timing/concurrency (test_concurrent_scoped_ledger_on_owner_loop và
Verify interruption start timing); không sửa hoặc stage chúng để làm test xanh.

## Ví dụ riêng từng nhánh và kết quả kiểm tra

    python -m examples.orchestrator_recovery_offline --scenario revision
    python -m examples.orchestrator_recovery_offline --scenario evidence
    python -m examples.orchestrator_recovery_offline --scenario retry
    python -m examples.orchestrator_recovery_offline --scenario no_action
    python -m examples.orchestrator_recovery_offline --scenario source_candidate
    python -m examples.orchestrator_recovery_offline --scenario source_unresolved

Tất cả dùng graph/entrypoint thật với providers/readers synthetic, không có I/O live.
source_candidate minh họa Verify-before-apply và từ chối candidate chưa đủ proof,
không minh họa một nguồn pháp lý đã được VERIFIED. Output lưu folder fixture mới
có UUID để không ghi đè lượt trước.

Regression rộng: 1.074 passed, 1 failed ở test timeout 7A có deadline 0,3 giây
(test_verify_interruption_no_late_finalization[False]); cùng failure đã xuất hiện
ở baseline trước 7B. Chạy riêng test đó cùng toàn bộ 47 tests 7B: 48 passed.
Như vậy test baseline nhạy timing; không sửa nó hay bản sửa 7A để ép xanh.
Ruff check/format pass. Không chạy live, static type checker hoặc test suite ngoài
phạm vi graph + unit Tillegal. Các kết quả trên là lịch sử kiểm tra tại thời điểm triển khai 7B.

Lượt kiểm tra cuối bổ sung: 6 scenario examples đều chạy qua graph thật; bộ CLI
3 compatibility/artifact tests + 6 scenario tests: 9 passed. Tổng 47 tests 7B trước
đó và 6 scenario mới đã pass (53 trường hợp riêng); test timing 7A chạy riêng cùng
47 cases cho kết quả 48 passed. Ruff check và format --check: pass cho 15 files
Python thuộc thay đổi. Tại thời điểm kiểm tra 7B, các sửa prerequisite 7A chưa được commit.


## Bàn giao bổ sung prerequisites 7A

Commit bổ sung bao gồm report validation, telemetry scope, provider ledger tagging
và regression tests liên quan; checkout đến commit này không còn phụ thuộc các
file 7A chưa được Git theo dõi. Lượt review trước bàn giao chạy toàn bộ tests:
1.186 passed; Ruff check pass. Sáu kịch bản recovery offline chạy qua graph thật.
Không gọi dịch vụ live; các giới hạn source repair nêu trên vẫn giữ nguyên.

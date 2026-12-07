# Summary contract recovery — 07/12/2026

Các thay đổi được lưu tại repo này, chưa commit hoặc push. Không gọi model live, không sửa database.

## File và logic

- `src/applications/tillegal/agents/response/prompts.py`: prompt v2.3; phân biệt Judge explanation với nguồn; cấm tính ngày tuyệt đối từ ngày tương đối; giữ nguyên câu trích quan hệ thay thế, kể cả “Thông tư này”; thêm allowed_issue_evidence chỉ gồm evidence thực sự được chọn; đưa correction_feedback vào payload. Mapping chỉ là quyền tham chiếu, không chứng minh hỗ trợ ngữ nghĩa.
- `src/applications/tillegal/agents/response/schemas.py`: sau kiểm tra schema và abstention, thu thập các vi phạm theo unit thay vì dừng ở unit đầu. Giữ error code đầu tiên để tương thích, thêm diagnostic.violations. Vẫn từ chối ngày suy diễn, trích sai contract, ID lạ và mapping sai. Không tự viết lại nội dung model. Dữ liệu sai schema chưa thể kiểm tra toàn bộ unit.
- `src/applications/tillegal/agents/response/agent.py`: nhận correction_feedback riêng; dùng cùng đường dựng prompt và giới hạn bytes hiện có; vẫn một provider call mỗi lần summarize.
- `src/applications/tillegal/graphs/multi_round.py`: dùng retry node hiện có; scope error được retry như lỗi reference/mapping. Lượt sửa nhận chẩn đoán code tạo, giữ telemetry lần trước. Tổng số retry Summary tối đa min(1, max_summary_retries); cấu hình 0 vẫn tắt retry. Lượt sửa phải qua validator và render như lượt đầu. Lỗi provider vẫn theo nhóm retry hiện có, cùng ngân sách này; không tăng quota ngầm.
- `scripts/replay_summary_contract.py`: chỉ đọc response đã lưu và fixture JSON tùy chọn, không khởi tạo live provider. Ghi kết quả từng lần, diagnostics và kiểm tra binding đầu vào Verify. Thất bại trả exit code 1.
- `tests/unit/applications/tillegal/test_summary_contract_recovery.py`: nhiều unit lỗi đều được báo, ID lạ không gây KeyError, input không đổi; kiểm tra mapping và feedback trong prompt.
- `tests/graph/test_summary_reference_retry.py`: bổ sung kiểm tra scope retry, feedback và giới hạn khi cấu hình 0/1/3.

## Ảnh hưởng

Không đổi Search/Judge, archive, evidence IDs, claim/citation IDs, carrier schema hoặc Verify binding. Summary revision giữ đường xử lý riêng, không tự nhận retry mới. Prompt chung áp dụng cả revision nên hướng dẫn trích nguồn và mapping rõ hơn. Payload dài hơn đôi chút; khi retry có thêm một request và vẫn bị ràng buộc bởi ngân sách provider/runtime, timeout và giới hạn input. Không bảo đảm phục hồi mọi lỗi model; lần sửa vẫn sai thì trả lỗi, không xuất bản draft sai contract.

## Kiểm tra

49 tests liên quan đã qua (Summary, document paraphrase binding, retry và revision). Ruff đã sửa import và kiểm tra các file thay đổi. git diff --check qua.

Replay ca multi-964c6b3a8ea34d8686af0f9082d75351: lần đầu báo ba vi phạm (ngày suy diễn; câu thay thế không nguyên văn; mapping issue–evidence sai). Fixture sửa cả ba đạt DRAFT_UNVERIFIED, binding đầu vào Verify PASSED. Đây là response thứ hai dựng rõ ràng cho kiểm thử, không phải model tự sửa, không Verify ngữ nghĩa/pháp lý.

Fixture tại `tmp/summary-offline-corrected-fixture.json`; report tại `tmp/summary-offline-check.json`. Chúng là artifact kiểm thử local, không phải dữ liệu nguồn production.

## PowerShell chạy offline

```powershell
Set-Location 'D:\Trang\TilLegal (Legal AI)\tillegal-ai-evidence-guards'
& '..\tillegal-ai\.venv\Scripts\python.exe' -m scripts.replay_summary_contract `
  --run 'tmp/summary-judge-online/multi-964c6b3a8ea34d8686af0f9082d75351' `
  --retry-response 'tmp/summary-offline-corrected-fixture.json' `
  --output 'tmp/summary-offline-check.json'
```

Bỏ --retry-response để chỉ tái hiện output lỗi gốc; exit code 1 là kết quả mong đợi trong ca đó. Lệnh trên dùng Python của venv ở thư mục kế bên để chạy code trong working directory hiện tại; không đọc .env hoặc gọi Supabase/Gemini.


## Bổ sung sau ca multi-7799a7052d74469f9a36176d32611443

Ca này lần đầu lỗi HTTP 503, lần sau model đổi dấu chấm phẩy nguồn thành dấu chấm. Sửa prompt v2.4 yêu cầu giữ cả dấu câu, cho phép chọn đoạn con liên tục kết thúc trước dấu câu nhưng không tự thêm dấu câu. Validator trích nguyên văn không bị nới lỏng.

Retry được tách thành tối đa một lượt do lỗi dịch vụ thuộc nhóm transient hiện có và một lượt sửa contract. Tổng tối đa ba lần summarize (mỗi lần một provider call, không tính subattempt bên trong provider nếu có). max_summary_retries=0 tắt cả hai; giá trị dương bật mỗi loại tối đa một. Không tăng giới hạn token, deadline hoặc ledger. Telemetry giữ lịch sử hai lần trước và feedback contract vẫn được giữ nếu ở giữa có lỗi dịch vụ. Không lặp Search/Judge. Recursion budget của graph được điều chỉnh cho tối đa hai retry. Phần mô tả ngân sách retry cũ phía trên được thay bởi quy tắc này.


## Hiển thị Verify

Bỏ hai nhãn UNKNOWN mặc định legal_version/source_authority khỏi câu cảnh báo tổng hợp ở graphs/display.py. Giữ report gốc, trạng thái overall và kiểm tra semantic/binding. Khi bật temporal vẫn hiển thị cảnh báo hiệu lực UNKNOWN; vẫn hiển thị lỗi kiểm chứng thật. Test test_final_display.py kiểm tra cảnh báo mặc định biến mất nhưng report không bị sửa. Phần report kỹ thuật chi tiết vẫn có các dimension UNKNOWN để chẩn đoán.

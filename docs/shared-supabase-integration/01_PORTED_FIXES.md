# Port có chọn lọc

| Nhóm | Main trước sửa | Thực hiện |
|---|---|---|
| Verify native | Có từ nhánh f2de354 | Giữ constructor/live proof guards và contract |
| Conversation/Refine/expanded temporal/recovery/API | Có trên main | Giữ; regression suite xác nhận |
| Structured exact lookup, canonical issue mapping | Thiếu delta9d3ea33 | Port query/exact.py, services/exact_lookup.py, exact repository và Search routing |
| Binding/ownership/Accumulator/citations | Thiếu integrity hardening | Port contracts, accumulator, renderer, graphs/display và tests runtime |
| Verify semantic | Có owner-loop/expanded prompt trên main | Giữ; port regression correction từ9d3ea33, không đè bằng bản Verify cũ |
| RPC diagnostics/project guard | Chưa đầy đủ | Port và thêm structured timeout mapping |
| BM25 reviewed hash | Hash cũ không khớp DB | Giữ legacy hash và thêm đúng một reviewed hash6166638d; drift khác vẫn fail |

Không cherry-pick toàn branch, không thay logic Judge/Verify để ép kết quả. Tests exact/integrity, temporal, API và toàn suite đã chạy.

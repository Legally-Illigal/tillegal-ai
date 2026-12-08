# Bản gộp để test — 07/12/2026

- Nền: repo `D:\Trang\TilLegal (Legal AI)\tillegal-ai-evidence-guards`, commit `686b5e0`.
- Snapshot toàn bộ 24 file sửa và 12 file mới chưa commit ở repo đó: `1a7e911`.
- Gộp nhánh GitHub `perf/optimize-chunking` tại `8b0ae6a`.
- Bản gộp không có xung đột Git. Repo nguồn giữ nguyên; không push.
- `.env` được sao chép riêng từ repo nguồn, vẫn được Git ignore.
- Theo yêu cầu giữ agent giống ổ D: đã khôi phục `agents/verify/temporal.py` và test tương ứng về bản nguồn. Đối chiếu 73 file agent/provider/config/runtime: không có khác biệt; `.env` cũng giống bản nguồn. Retrieval vẫn giữ thay đổi từ nhánh search, gồm quy tắc loại ngày kết thúc; Verify giữ quy tắc ngày kết thúc của bản ổ D.

## Kết quả kiểm tra

- Trước khi khôi phục Verify theo ổ D: `pytest tests/unit tests/graph tests/integration -q`: **1747 passed**, 415,42 giây.
- Sau khi khôi phục Verify: `pytest tests/graph/test_verify_temporal.py -q`: **50 passed**.
- Workflow fixture hoàn thành 2 vòng Search/Judge, Summary thành công, không có lỗi.
- Đối chiếu SHA-256: đủ 36 file local, không file nào bị thay đổi nội dung sau khi gộp.
- Script PowerShell hợp lệ về cú pháp. Chưa chạy API server hoặc truy vấn live.

## Chạy thử trong PowerShell tại thư mục này

```powershell
# API, dùng cấu hình và credentials local
powershell -ExecutionPolicy Bypass -File .\run-merge-test.ps1

# Workflow fixture, không gọi model/search live
powershell -ExecutionPolicy Bypass -File .\run-merge-test.ps1 -Mode fixture

# Workflow search/Judge/Summary live, có sử dụng API và quota
powershell -ExecutionPolicy Bypass -File .\run-merge-test.ps1 -Mode live -Question "Câu hỏi cần kiểm tra"

# Bộ test
powershell -ExecutionPolicy Bypass -File .\run-merge-test.ps1 -Mode tests
```

Launcher ưu tiên `.venv` của bản test; nếu chưa có thì dùng Python và dependencies của repo gốc, nhưng chạy code từ thư mục bản test. Có thể tạo môi trường riêng bằng `uv sync --all-groups`.

Launcher tắt auto-migrate và crawl worker khi khởi động. Nhánh mới có 4 migration SQL ngày 05–06/12; chưa áp dụng lên database. Search live vẫn dùng database trong `.env`; kết quả trên dữ liệu hiện có chưa chứng minh tác động của việc reingest/reindex theo code mới. Nếu cần kiểm tra thay đổi schema/indexing, dùng database test và áp dụng migration ở đó trước.

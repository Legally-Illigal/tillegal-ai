# Bổ sung Markdown từ Word cho văn bản VBPL

[Script](./backfill_vbpl_word.py) dùng khi **bản ghi VBPL đã tồn tại nhưng chưa có nội dung chuẩn hóa**, còn bạn có bản DOCX/DOC từ nguồn khác. Script không tải file từ URL: URL dùng để ghi nhận xuất xứ. Không cần thêm bảng, chạy migration hay chạy [SQL sửa tham chiếu Markdown](./backfill_raw_content_ref_markdown.sql).

## Chuẩn bị

Chạy các lệnh dưới đây từ thư mục gốc dự án, với môi trường Python của dự án (`uv sync` nếu chưa cài dependencies). Cấu hình `DATABASE_URL` trong môi trường hoặc `.env`. Khi ghi thật cần thêm `SUPABASE_URL` và `SUPABASE_SERVICE_ROLE_KEY` **cùng project** với database, quyền ghi bucket `vbpl-raw` và môi trường chạy được model embedding như worker. DOCX không cần Antiword; DOC cũ cần lệnh `antiword` trên PATH.

Tạo CSV UTF-8, ví dụ `tmp/word-batch/manifest.csv`:

```csv
source_record_id,file,source_url
113462,files/14-2016.docx,https://example.org/nguon-van-ban
```

Thay URL minh họa bằng nguồn thực. Đường dẫn Word tương đối được tính từ **thư mục chứa CSV**. Mỗi ID một dòng, một bản Word đầy đủ; đặt trường có dấu phẩy trong dấu nháy kép.

## Xem trước rồi áp dụng

```powershell
uv run python -m scripts.backfill_vbpl_word tmp/word-batch/manifest.csv
```

Mặc định chỉ đọc DB và ghi Markdown UTF-8 vào `tmp/vbpl-word-preview/<ID>.md` (đổi bằng `--preview-dir`). Đối chiếu nội dung, phụ lục với tiêu đề, số hiệu, cơ quan và ngày ban hành in trên terminal. Cảnh báo không tìm thấy số hiệu không tự chặn apply; xóa dòng chưa xác minh khỏi CSV.

Nếu đã duyệt hoặc sửa Markdown, lưu file UTF-8 rồi chạy lệnh dưới đây. Không chạy lại bước tạo preview sau khi sửa vì bước đó ghi đè file. Nếu đã dùng thư mục preview riêng, truyền cùng `--preview-dir` khi áp dụng.

```powershell
uv run python -m scripts.backfill_vbpl_word tmp/word-batch/manifest.csv --apply --use-preview
```

Lệnh này dùng nguyên nội dung preview theo ID để upload và lập chỉ mục, đồng thời lưu Word gốc và URL nguồn. Với bản ghi mới backfill, nếu preview thiếu, rỗng hoặc không phải UTF-8, dòng đó báo lỗi trước khi upload, không tự chuyển lại từ Word.

Nếu muốn chuyển lại từ Word thay vì dùng preview:

```powershell
uv run python -m scripts.backfill_vbpl_word tmp/word-batch/manifest.csv --apply
```

Script lưu Word và Markdown theo SHA-256, bổ sung metadata xuất xứ, cập nhật tham chiếu Markdown trên đúng dòng rồi lập chỉ mục. Không sửa URL VBPL, PDF gốc hay danh sách tệp crawler phát hiện. Nếu đã có tham chiếu nội dung hoặc metadata Markdown, dòng được bỏ qua thay vì ghi đè.

**Chạy lại:** nếu index lỗi sau khi DB đã cập nhật, chạy lại cùng lệnh `--apply`. Script nhận ra trạng thái chờ index trong metadata, đọc Markdown từ Storage, kiểm tra hash rồi index lại. Dòng hoàn tất sẽ được bỏ qua. Nếu upload lỗi trước khi cập nhật DB, có thể có object chưa được tham chiếu; chạy lại cùng file dùng lại đường dẫn theo hash. Lỗi của một dòng được báo theo ID, các dòng sau vẫn được xử lý; mã thoát khác 0 nếu có dòng lỗi.

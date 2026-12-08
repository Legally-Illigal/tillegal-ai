# Chạy AI như bản tích hợp web local

Nhánh này gồm Summary mới và các sửa AI runtime/Judge của bản web ổ D; phân quyền giữ như main.
Không chứa frontend/backend hoặc khóa, dữ liệu Supabase, launcher/config ngoài repo.
Không bảo đảm model luôn trả cùng câu chữ hoặc hết 429/503.

## Cấu hình riêng

Tạo .env từ .env.example và điền các thông tin dự án của bạn. Không commit .env.
Cần GOOGLE_API_KEY, các thiết lập Supabase mà runtime yêu cầu, và AI_SERVICE_TOKEN.
AI_SERVICE_TOKEN phải trùng token BE dùng để gọi AI; launcher không tự tạo token mới.
Nếu dùng lại dự án local, tái sử dụng cấu hình riêng đang hoạt động, không đưa lên GitHub.
Tên model và các biến còn lại theo .env của bạn; không tự đổi model khi đồng bộ code.

## Chạy trong CMD ở thư mục repository

```cmd
".venv\Scripts\python.exe" -B -m scripts.run_web_local
```

Môi trường Python cần được cài dependencies theo pyproject.toml/uv.lock.
Entry point nạp .env và áp dụng profile local, nhưng giữ phân quyền theo main:
- User dùng single_agent/lean; lawyer dùng multi_agent/full, như main. Live được bật có chủ ý.
- Judge input limit 15.000 token.
- Tắt auto migrations, crawl worker và checkpointer.
- Bind 127.0.0.1:8000. BE cần trỏ AI BaseUrl vào địa chỉ này.
- Giữ retry lồng nhau cũ: provider transient_retries=2, timeout Judge 90 giây,
  bridge 95 giây; ngân sách Orchestrator theo cấu hình, không ép thành hai retry.
- Pacing chung theo model khoảng 12 request/phút trong một tiến trình.
- Judge có correction feedback cho output sai ID/tính nhất quán; không thay nhãn để ép đủ.

Nếu terminal AI cũ đang chạy, nhấn Ctrl+C ở terminal đó trước khi mở bản này.
Chỉ một server được giữ cổng 8000. FE/BE vẫn cần được chạy và cấu hình riêng.
Triển khai trên máy chủ/container dùng entry point triển khai và inject tương đương
các biến profile; địa chỉ 127.0.0.1 của launcher này chỉ dành cho tích hợp local.
GitHub chỉ lưu code; push không tự triển khai hoặc chuyển các secrets.

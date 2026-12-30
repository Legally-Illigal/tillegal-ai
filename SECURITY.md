# Security Policy

## Báo cáo lỗ hổng

Không mở public issue cho vấn đề bảo mật. Dùng tính năng **Report a vulnerability** (private security advisory) của GitHub trên repo này.

Nội dung báo cáo nên gồm: mô tả lỗi, thành phần/đường dẫn bị ảnh hưởng, các bước tái hiện, log liên quan (đã xoá secret).

## Nguyên tắc bảo mật của repo

- Secret (API key, service-role key, `DATABASE_URL`) không bao giờ vào source control hay log; cấu hình qua `.env` (git-ignore) hoặc `env_file` của Docker.
- Service-role key bypass Row Level Security — chỉ chạy phía server.
- Phiên bản được hỗ trợ: nhánh `main` mới nhất.

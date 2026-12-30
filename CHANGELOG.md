# Changelog

Format theo [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased] - 2026-12

### Added

- Long-conversation hardening: context pruning, draft salvage, Viettel LLM audit (#38)
- Judge giữ chứng minh đã duyệt qua các vòng incremental; guard chặn rebind khi recovery đổi nguồn (#39)
- Chuẩn hoá "bề mặt" fact an toàn + parse khoảng thời gian viết bằng chữ tiếng Việt (#40)
- Verify soft-partial theo claim; nhãn ngữ nghĩa cho stage verify; chi tiết "Đã tra cứu thêm..." khi recovery
- Crawl VBPL hằng ngày: worker lease, upload Storage, parse legal nodes, chunk + embedding E5

### Fixed

- Chấp nhận provision còn hiệu lực từ đạo luật sửa đổi trước khi đạo luật được nêu không sửa nó
- Cấm metadata-derived dates và effect status trong unit content
- Bỏ hậu tố cảnh báo "chưa xác định điều/khoản/điểm" trong citation display

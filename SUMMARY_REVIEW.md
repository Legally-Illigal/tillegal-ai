# Summary AI — bản gom để review

Ngày: 08/12/2026.
Nhánh: codex/summary-answer-basis-review.
Nền GitHub: main tại 2fe4d1accf0d43d984dc065aaa1e5355280d9cf7 (PR #31).

## Thay đổi

- agents/response/prompts.py: yêu cầu tổng hợp trực tiếp theo câu hỏi, tránh lặp và liệt kê luật; chỉ dùng evidence, giữ điều kiện/ngoại lệ, coverage và statement_type. Rút gọn phần prompt mới để test revision vẫn nằm trong giới hạn đầu vào cũ.
- agents/response/presentation.py (mới): dựng căn cứ riêng từng citation với tên, điều/khoản/điểm và URL có sẵn; không đổ trích đoạn dài vào nội dung chat. Lọc cảnh báo thiếu danh sách điều kiện bị lặp chỉ khi cùng issue, văn bản, năm và điều.
- graphs/display.py: phần trả lời đi trước căn cứ, kết quả Verify từng ý và giới hạn. Không biến nguồn hỗ trợ nội dung thành kết luận đủ điều kiện pháp lý.
- src/application/services/chat_service.py: truyền web_compatible=True để giữ delimiter mà FE hiện có đang đọc; không đổi payload citations hay SSE.
- Ba file test: test_answer_with_basis.py (mới), test_final_display.py, test_consultation_stream.py; kiểm tra bất biến nguồn, trạng thái Verify và hợp đồng HTTP/SSE.
- docs/summary-native/README.md: mô tả phạm vi và giới hạn.

## Không nằm trong commit

FE, BE, Query, Judge/retry, conversation, runtime/config, .env, khóa API và launcher. Các thay đổi chưa commit ở repo C cũ và repo D được giữ nguyên. Renderer snapshot và schema công khai không đổi. Full source vẫn giữ trong citations[].citedText. Khả năng bấm link phụ thuộc FE sử dụng sourceUrl; thay đổi AI không bổ sung linkify cho phần nội dung thuần văn bản.

## Kiểm tra thực tế

- 88 test Summary/display/revision/HTTP/SSE pass (32.18 giây) trên bản review.
- Ruff check bảy file Python thay đổi: pass.
- git diff --check: pass.
- Lượt đầu 87 pass, một test revision vượt SUMMARY_INPUT_LIMIT; đã rút gọn prompt mới, giữ nguyên giới hạn và chạy lại toàn bộ lựa chọn trên thành công.
- Các test sử dụng fixture/mocks: không chứng minh chất lượng tổng hợp của model live hoặc độ chính xác pháp lý thực tế. Không gọi API live, migrations, ghi database hoặc push trong lần gom này.

## Xem diff trước khi đưa lên GitHub

```powershell
git diff origin/main...HEAD --stat
git diff origin/main...HEAD
git show --stat HEAD
```

Chưa push. Nhánh feature/judge-refinement-citation-context cũ không còn trên remote; nội dung đã có trên main qua PR #31. Repo review là Git worktree trên ổ C và dùng chung metadata với repo tillegal-ai gốc ở ổ C; không di chuyển hoặc xóa thư mục thủ công.

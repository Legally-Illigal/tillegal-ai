# Summary AI — bản review ổ C

Cập nhật 09/12/2026. Nhánh: codex/summary-answer-basis-review.
Nền so sánh đã lấy từ GitHub: main tại 2fe4d1accf0d43d984dc065aaa1e5355280d9cf7 (PR #31).
Commit trước: 025e32a; bản cập nhật tiếp theo chỉ bổ sung Summary mới từ bản web ổ D.

## Các thay đổi được gom

1. src/applications/tillegal/agents/response/prompts.py: v2.11-answer-selection; chọn kết luận trực tiếp theo câu hỏi, chỉ giải thích cần thiết, tránh lặp/định nghĩa ngoài trọng tâm, trả lời từng phần và giữ mọi giới hạn nguyên văn, coverage, application, revision.
2. src/applications/tillegal/agents/response/presentation.py: căn cứ từng citation có tên/vị trí/URL, không đổ trích đoạn dài; dedup giới hạn có kiểm soát. Tách hai mẫu câu dẫn nhãn hiệu lặp đã quan sát ở lớp hiển thị khi cùng issue, source_statement và draft khớp claim; trường hợp không chắc giữ nguyên. Claim/answer_draft gốc không sửa.
3. src/applications/tillegal/graphs/display.py: thứ tự trả lời, căn cứ, Verify từng ý, giới hạn; dùng projection hiển thị mà không sửa snapshot Verify.
4. src/application/services/chat_service.py: web_compatible=True, giữ delimiter FE đang đọc và cấu trúc citations/HTTP/SSE cũ (đã có từ commit trước).
5. tests/graph/test_answer_with_basis.py: kiểm tra không mất citation, không sửa snapshot, giữ scope/ngoại lệ và fallback an toàn khi không đủ điều kiện tách câu dẫn.
6. tests/graph/test_final_display.py: cập nhật kỳ vọng hiển thị (commit trước).
7. tests/integration/test_consultation_stream.py: hợp đồng citation HTTP/SSE (commit trước).
8. docs/summary-native/README.md: phạm vi, kết quả rà lượt thực tế và tiêu chí đánh giá văn phong.
9. SUMMARY_REVIEW.md: báo cáo này.

## Không nằm trong các commit Summary

Không gom FE/BE, Query, Judge/incremental, retry/backoff/timeout, pacing chung,
conversation, runtime/config, launcher, .env, khóa API hoặc artifacts hội thoại.
Các sửa đó vẫn ở bản D hoặc repo C gốc; không bị hoàn tác hay chuyển theo.
Không sửa schema công khai, renderer snapshot hoặc cơ chế Verify binding.
Chưa triển khai vị trí citation chi tiết đến Mẫu số/Mặt sau/Mục; không suy vị trí từ nội dung.

## Kiểm tra và giới hạn

Bộ test offline Summary/display/revision/HTTP/SSE được chạy lại tại bản review ổ C.
Kết quả: 90 test pass (34.72 giây); Ruff check pass; git diff --check pass.
Các kiểm tra này dùng fixture/mocks và kiểm hợp đồng, không chứng minh chất lượng model.
Lượt v2.11 quan sát trên web đã giảm bốn đoạn xuống hai nhưng vẫn diễn đạt gần nguyên văn;
không báo rằng văn phong tổng hợp đã được giải quyết hoàn toàn.
Lỗi Judge incremental làm rơi nguồn từng usable được ghi nhận nhưng không sửa trong gói này.
Không gọi thêm API live, ghi database, migrations hoặc push trong lần gom.

## Xem thay đổi

```powershell
git diff origin/main...HEAD --stat
git diff origin/main...HEAD
git show --stat HEAD
```

Đây là Git worktree ổ C, dùng chung metadata với repo tillegal-ai gốc ở ổ C.
Không di chuyển/xóa thủ công thư mục worktree.

# AI web — bản review ổ C (Summary và runtime local)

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

## Bổ sung để chạy cùng hành vi AI local

Theo yêu cầu tiếp theo, nhánh không còn chỉ chứa Summary:
- agents/judge/agent.py và graphs/multi_round.py: correction feedback và retry hữu hạn khi
  output sai reference/consistency, giữ schema/validator và không giả verdict thành công.
- runtime_profile.py: pacing chung giữa các agent, cùng tùy chọn full pipeline single_agent.
- core/config.py: khai báo và đọc ORCHESTRATOR_SINGLE_AGENT_FULL_ENABLED.
- docs/judge-native/README.md, tests/graph/test_multi_round_workflow.py,
  tests/unit/test_orchestrator_profile.py: tài liệu và regression tương ứng.
- scripts/run_web_local.py: entry point cùng profile run-ai.py ngoài repo D,
  không copy/generate secrets; AI_SERVICE_TOKEN phải được cấu hình khớp BE.
- docs/web_local_runtime.md, tests/unit/test_web_local_launcher.py: cách chạy/test launcher.
Context retry fix đã có trên main và giống D nên không tạo thay đổi mới cho nó.
Giữ retry/timeout cũ và pacing chung theo yêu cầu; không đem backoff 5–10 giây hoặc
cấu hình ép hai retry đã hoàn tác trở lại.

Không chuyển FE/BE, .env, token, database, artifacts hay cấu hình riêng máy.
Không hạ phiên bản các file khác đã có thay đổi trên main so với nền D cũ.
Các file code AI được đồng bộ trong đợt này và Summary đã đối chiếu khớp bản D.
Các sửa source-location chi tiết Mẫu số/Mặt sau/Mục chưa được triển khai.
Push chỉ đưa code lên GitHub; chạy cùng hành vi cần đúng cấu hình/model/dữ liệu và FE/BE.

## Kiểm tra và giới hạn

Bộ test offline Summary/display/revision/HTTP/SSE được chạy lại tại bản review ổ C.
Kết quả: 90 test pass (34.72 giây); Ruff check pass; git diff --check pass.
Các kiểm tra này dùng fixture/mocks và kiểm hợp đồng, không chứng minh chất lượng model.
Lượt v2.11 quan sát trên web đã giảm bốn đoạn xuống hai nhưng vẫn diễn đạt gần nguyên văn;
không báo rằng văn phong tổng hợp đã được giải quyết hoàn toàn.
Lỗi Judge incremental làm rơi nguồn từng usable được ghi nhận nhưng chưa sửa; cơ chế đó vẫn giống local.
Kiểm tra runtime bổ sung: 192 test offline pass (59.22 giây) và 2 test launcher pass; lint pass.
Không gọi thêm API live, ghi database, migrations hoặc push trong lần gom.

## Xem thay đổi

```powershell
git diff origin/main...HEAD --stat
git diff origin/main...HEAD
git show --stat HEAD
```

Đây là Git worktree ổ C, dùng chung metadata với repo tillegal-ai gốc ở ổ C.
Không di chuyển/xóa thủ công thư mục worktree.

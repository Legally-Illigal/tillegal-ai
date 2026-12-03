# Demo trong VSCode

Mở `D:\DOWNLOAD\tillegal-main-final-integration`. Terminal PowerShell; không cần activate vì gọi Python3.12 có sẵn. Giữ credentials ở file cũ được phép đọc, không copy key vào workspace mới hoặc màn hình trình chiếu.

```powershell
Set-Location 'D:\DOWNLOAD\tillegal-main-final-integration'
$env:PYTHONIOENCODING='utf-8'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
$py='D:\DOWNLOAD\tillegal-ai-4agent\.venv\Scripts\python.exe'
& $py -B scripts/run_shared_demo.py --help
$q='Tra cứu khoản 2 Điều 8 Nghị quyết 58/2026/NQ-HĐND của HĐND Thành phố Hà Nội.'
& $py -B scripts/run_shared_demo.py --allow-live --full-profile --verify-resolve-source --env-file 'D:\DOWNLOAD\tillegal-verify-publish\.env' --question $q --as-of-date 2026-12-01 --top-k 5 --max-search-rounds 2 --max-judge-retries 0 --max-summary-retries 0 --timeout-seconds 240 --output-root docs/shared-supabase-integration/_evidence/manual-demo
```

Lệnh đã dùng thành công với output-root live-case1-canonical-authority; manual-demo sẽ tạo run mới và tiêu quota. Ledger task-generation-ledger.json dùng chung tối đa20 generations, hiện đã dùng12; không xóa ledger để reset hạn mức. Đổi `$q` để đổi câu hỏi. Ngày trên là ngày rehearsal; chỉ đổi khi thực sự muốn đánh giá ngày khác. `--full-profile` bật Verify/expanded/temporal/recovery theo config, không ép routing. Ctrl+C dừng await; provider I/O đã gửi có thể còn xử lý.

Kết quả ở thư mục run được in cuối: output.json, events đánh số, conversation.json, display.txt, verify/, recovery/. API-compatible projection của rehearsal ở api_projection.json (không phải HTTP call mới). Bảng token/cost chi tiết trong task ledger; estimated cost là paid-rate estimate, không phải phí Free Tier.

Fallback không gọi mạng/model:

```powershell
& $py -B scripts/run_shared_demo.py --replay docs/shared-supabase-integration/_evidence/live-case1-canonical-authority/multi-d3969e6c04cb42bf9740c576e94a5602
& $py -B scripts/run_shared_demo.py --replay docs/shared-supabase-integration/_evidence/live-case2/multi-b4785dc7f57e4ffb83084531989eb82f
```

Replay in rõ RECORDED DEMONSTRATION — NOT A NEW LIVE EXECUTION, gồm final answer, node trace và claim/quote/dimensions. Có thể mở event cụ thể bằng VSCode để xem chi tiết, không cần chiếu full JSON/prompts.

Lời dẫn: “Nhóm minh họa tra cứu đúng Khoản2 Điều8. Search lấy đoạn thật, Judge đánh giá đủ căn cứ, Summary gắn claim/citation, Verify kiểm tra hỗ trợ và quote. COMPLETE là hoàn tất kỹ thuật; UNVERIFIED giữ lại giới hạn hiệu lực/thẩm quyền/phiên bản.” Với ca2 chỉ rõ Refine và câu trả lời có giới hạn, không hứa có đủ mọi điều kiện.


## Cập nhật final acceptance

Judge application budget đã sửa10240 sau đo saved request8203 tokens; không còn là giới hạn provider8000. API reportedValidity đã sửa đường truyền từ bound temporal metadata. Ba rechecks mới chưa đạt full live hiệu lực (Query invalid citation, rồi provider503). Ledger hiện16/20; không tự gọi lại/reset khi provider liên tiếp503. Xem11_FINAL_ACCEPTANCE.md; các kết quả12/20 và Case3 token-limit ở trên là lịch sử, không phải trạng thái cuối.

# Báo cáo Ablation: `Exp 2 (V3_ResolveSource)` & `Exp 3 (V2_Batch)`

- **Dataset:** `ViLegalVerify-50-v1.1` | **Model:** `gemini-3.5-flash-lite` | **Prompt control:** `verify-semantic-v2` (giữ nguyên tuyệt đối, không tinh chỉnh)

---

## Phần 1 — `Exp 2: V3_ResolveSource` (Bật `VerifyReadRepository` đọc mở rộng từ PostgreSQL)

Chạy `VerifyAgent` thật với `ContextBuilder(reader=VerifyReadRepository(DATABASE_URL))` ở chế độ `REPEATABLE READ READ ONLY` trên 12 ca (8 ca `INSUFFICIENT_CONTEXT` + 4 ca đối chứng).

| Case ID | Subtype | Gold (`no-DB`) | DB State | Exp Blocks | Chars (Trước -> Sau) | `V1 (no-DB)` -> `V3 (DB)` | Tokens (V1 -> V3) | Latency (ms) | Nhận xét / Bằng chứng DB |
| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `VLV-43` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `FOUND` | 14 | 327 -> 3036 | `INSUFFICIENT_CONTEXT` -> **`SUPPORTED`** | 2290 -> 4716 | 4403.3 | Claim C1 cho rằng hành vi tạo bản sao tạm thời có tính chất kỹ thuật trong quá trình truyền dẫn dữ liệu theo điểm a khoản 3 Điều 20 Luật Sở hữu trí tuệ thuộc trường hợp ngoại lệ không cần... |
| `VLV-44` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `FOUND` | 18 | 482 -> 3902 | `INSUFFICIENT_CONTEXT` -> **`SUPPORTED`** | 2237 -> 5302 | 10807.8 | Claim nêu đúng nội dung quy định tại điểm a khoản 5 Điều 29 Luật Sở hữu trí tuệ về ngoại lệ không bị ngăn cấm đối với hành vi sao chép cuộc biểu diễn chỉ để thực hiện các quyền khác theo ... |
| `VLV-45` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `FOUND` | 17 | 398 -> 3706 | `SUPPORTED` -> **`CONTRADICTED`** | 2131 -> 5393 | 8201.6 | Claim xác định tác phẩm khuyết danh thuộc trường hợp 'Nhà nước là chủ sở hữu', nhưng theo khoản 2 Điều 42 Luật Sở hữu trí tuệ, đây là trường hợp 'Nhà nước đại diện quản lý quyền tác giả, ... |
| `VLV-46` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `FOUND` | 16 | 795 -> 4925 | `INSUFFICIENT_CONTEXT` -> **`INSUFFICIENT_CONTEXT`** | 2428 -> 5472 | 9014.9 | Claim dẫn chiếu tới khoản 3 và khoản 4 Điều 25 Nghị định 65/2023/NĐ-CP để khẳng định các yêu cầu về ngôn ngữ và đơn cơ sở của Đơn Madrid có nguồn gốc Việt Nam. Tuy nhiên, ngữ cảnh chỉ chứ... |
| `VLV-47` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `SNAPSHOT_CHANGED` | 0 | 404 -> 404 | `INSUFFICIENT_CONTEXT` -> **`INSUFFICIENT_CONTEXT`** | 2301 -> 2146 | 10554.3 | Doan trich bi cat cut ngay tai dau hai cham (TRUNCATED_EXCERPT) va khong chua thong tin ve thoi han 06 thang hay 12 thang nhu trong claim. |
| `VLV-48` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `SNAPSHOT_CHANGED` | 0 | 481 -> 481 | `INSUFFICIENT_CONTEXT` -> **`ERROR:VERIFY_SNAPSHOT_CHANGED,GEMINI_SERVICE_UNAVAILABLE`** | 2357 -> None | 15663.6 | Lỗi: VERIFY_SNAPSHOT_CHANGED,GEMINI_SERVICE_UNAVAILABLE |
| `VLV-49` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `SNAPSHOT_CHANGED` | 0 | 442 -> 442 | `CONTRADICTED` -> **`CONTRADICTED`** | 2177 -> 2272 | 5336.3 | Claim đề cập đến Giấy chứng nhận đăng ký nhãn hiệu được gia hạn nhiều lần liên tiếp, mỗi lần 10 năm, nhưng đoạn trích R1 chỉ quy định về Bằng độc quyền kiểu dáng công nghiệp (được gia hạn... |
| `VLV-50` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `SNAPSHOT_CHANGED` | 0 | 504 -> 504 | `PARTIALLY_SUPPORTED` -> **`PARTIALLY_SUPPORTED`** | 2244 -> 2214 | 13694.7 | Ngữ cảnh đề cập đến việc sử dụng hợp lý tác phẩm để minh họa trong bài giảng nhằm mục đích giảng dạy mà không phải xin phép hay trả tiền bản quyền, nhưng không chứa các quy định chi tiết ... |
| `VLV-02` | `S1_faithful_paraphrase` | `SUPPORTED` | `FOUND` | 9 | 388 -> 2251 | `INSUFFICIENT_CONTEXT` -> **`PARTIALLY_SUPPORTED`** | 2285 -> 3906 | 8573.8 | Claim nêu đúng quy định chung về chủ thể, thời hạn 31 tháng và cơ quan nhận tài liệu cho đơn PCT vào giai đoạn quốc gia, tuy nhiên phần trích dẫn bị cắt dở ở dấu hai chấm và bỏ sót các tà... |
| `VLV-41` | `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | `FOUND` | 13 | 683 -> 5312 | `INSUFFICIENT_CONTEXT` -> **`NOT_SUPPORTED`** | 2453 -> 5060 | 10261.4 | Nội dung trích dẫn từ Điều 14 quy định về thủ tục kiểm soát an ninh đối với sáng chế và việc xử lý đơn khi thuộc diện bảo vệ bí mật nhà nước, hoàn toàn không có thông tin về việc miễn 100... |
| `VLV-27` | `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | `FOUND` | 10 | 690 -> 2335 | `PARTIALLY_SUPPORTED` -> **`PARTIALLY_SUPPORTED`** | 2343 -> 3995 | 8078.0 | Claim phản ánh đúng quy định về việc cá nhân sao chép hợp lý một phần để giảng dạy trực tiếp và không nhằm mục đích thương mại mà không phải xin phép hay trả tiền bản quyền, nhưng đã bỏ s... |
| `VLV-13` | `C1_numeric_temporal_flip` | `CONTRADICTED` | `FOUND` | 10 | 599 -> 2575 | `CONTRADICTED` -> **`CONTRADICTED`** | 2331 -> 3989 | 11871.0 | Claim nêu thời hạn 12 tháng cho nhãn hiệu hoặc kiểu dáng công nghiệp và 06 tháng cho sáng chế, nhưng văn bản quy định ngược lại: 06 tháng đối với đơn đăng ký kiểu dáng công nghiệp hoặc đơ... |

### Tổng kết phân tích `Exp 2 (V3_ResolveSource)`
1. **3 ca dẫn chiếu cùng Điều (`VLV-43` Điều 20, `VLV-44` Điều 29, `VLV-45` Điều 42) — Giải quyết dứt điểm 3/3 (100%):**
   - `VerifyReadRepository` mở rộng thành công **14–18 `document_blocks`** của toàn Điều cha (tăng ngữ cảnh từ ~330–480 ký tự lên 3,036–3,902 ký tự).
   - `VLV-43` và `VLV-44` chuyển từ `INSUFFICIENT_CONTEXT` -> **`SUPPORTED`** đúng với nội dung thật của điểm a khoản 3 Điều 20 và điểm a khoản 5 Điều 29.
   - **`VLV-45` (Phát hiện nổi bật):** Ở `V1 (no-DB)`, model bị ảo giác chấm `SUPPORTED`. Khi `V3` nạp đủ 17 blocks của Điều 42, model đọc được nguyên văn khoản 2 Điều 42 và phát hiện ngay sai lệch tinh tế (*"Nhà nước đại diện quản lý"* thay vì *"Nhà nước là chủ sở hữu"*, đồng thời bỏ sót ngoại lệ khoản 2 Điều 41), chuyển sang **`CONTRADICTED`** hoàn toàn chính xác!
2. **1 ca dẫn chiếu khác Điều (`VLV-46`: Điều 26 -> Điều 25) — Trung thực 100%:**
   - Mở rộng 16 blocks của Điều 26 (795 -> 4,925 ký tự), nhưng vì `VerifyReadRepository` chỉ duyệt cây con của `article` cha (không nhảy sang Điều 25), `V3` giữ nguyên **`INSUFFICIENT_CONTEXT`** — chứng minh giới hạn tự nhiên của intra-article DB expansion và vai trò tất yếu của `SEARCH_MORE` đối với cross-article references.
3. **4 ca cắt cụt tổng hợp (`VLV-47`..`VLV-50`):**
   - `VerifyReadRepository` phát hiện `content_sha256` của đoạn cắt không khớp `retrieval_chunks.content_sha256` lưu trong DB và từ chối trộn ngữ cảnh với mã **`VERIFY_SNAPSHOT_CHANGED`** (`expanded_blocks=0`) — xác nhận cơ chế phòng vệ tamper/snapshot của `VerifyReadRepository` hoạt động chuẩn xác.
4. **4 ca đối chứng (`VLV-02`, `VLV-41`, `VLV-27`, `VLV-13`):**
   - `VLV-41` (`N2`, bị regress do dấu hai chấm ở V1) -> mở rộng 13 blocks (5,312 chars) và **sửa đúng về `NOT_SUPPORTED`**.
   - `VLV-02` (`S1`, bị regress do dấu hai chấm ở V1) -> mở rộng 9 blocks (2,251 chars), thoát khỏi `INSUFFICIENT_CONTEXT` nhưng bị chấm `PARTIALLY_SUPPORTED` vì model thấy thêm các điểm `a, b, c, d, đ` liệt kê chi tiết tài liệu mà claim chỉ tóm gọn là *"các tài liệu theo quy định"*.
   - `VLV-27` (`P1`) và `VLV-13` (`C1`): **0 regression** khi mở rộng lên 2,335–2,575 ký tự.
   - **Chi phí mở rộng:** Tăng trung bình ~2x tokens/ca (từ ~2,200–2,500 lên ~3,900–5,470 tokens/ca) do toàn văn Điều luật dài gấp 4–9 lần chunk gốc.

---

## Phần 2 — `Exp 3: V2_Batch` (Per-Claim 50 Calls vs Batched 5 Claims/Call = 10 Batches)

| Metric | `V1` (Per-Claim, 50 calls) | `V2_Batch` (5 Claims/Call) | `Delta (V2_Batch - V1)` |
| :--- | :---: | :---: | :---: |
| **5-Class Macro-F1 (Chính)** | **0.8858** | 0.7661 | **-0.1197** |
| 5-Class Accuracy | **0.9000 (45/50)** | 0.7400 (37/50) | -0.1600 |
| 5-Class Weighted-F1 | **0.8969** | 0.7698 | -0.1271 |
| Binary Defect F1 (loại `INSUFFICIENT_CONTEXT`) | **0.9831** | 0.9474 | -0.0357 |
| **False Accept Rate (FAR — Defective)** | **0.0000** | 0.0667 | **+0.0667** |
| **False Reject Rate (FRR — SUPPORTED)** | **0.0833** | 0.5000 | **+0.4167** |
| Execution Success Rate | **1.0000 (50/50)** | 0.9000 (45/50) | -0.1000 |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 | 0.0000 | +0.0000 |
| **Tổng số LLM API Calls** | 50 | **11** (10 batches + 1 retry) | **-39 (-78%)** |
| **Tổng thời gian tường (Wall-Clock)** | 378.8s (tuần tự) | **227.7s** | **-151.1s (-39.9%)** |
| Latency trung bình / claim (ms) | 7576.4 ms | **4319.3 ms** | -3257.1 ms |
| **Tổng Tokens / Avg Tokens per claim** | 117664 / 2353.3 | **54397 / 1087.9** | **-53.8%** |

### Per-Class F1 (`V1` vs `V2_Batch`)

| Label | Support | `V1` F1 | `V2_Batch` F1 | `Delta F1` |
| :--- | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 12 | 0.9167 | 0.5714 | -0.3453 |
| `CONTRADICTED` | 12 | 0.9600 | 0.9167 | -0.0433 |
| `PARTIALLY_SUPPORTED` | 10 | 0.9524 | 0.9474 | -0.0050 |
| `NOT_SUPPORTED` | 8 | 0.9333 | 0.8235 | -0.1098 |
| `INSUFFICIENT_CONTEXT` | 8 | 0.6667 | 0.5714 | -0.0953 |

### Toàn bộ các ca sai / lỗi ở `V2_Batch` (13/50 ca)

| ID | Batch | Subtype | Gold | `V1` Pred | `V2_Batch` Pred | Loại | Errors | Ghi chú |
| :---: | :---: | :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| `VLV-02` | B07 | `S1_faithful_paraphrase` | `SUPPORTED` | `INSUFFICIENT_CONTEXT` | `INSUFFICIENT_CONTEXT` | **STILL_WRONG** | `-` | Claim nêu đúng thời hạn nhưng đoạn trích bị cắt cụt ở phần liệt kê các tài liệu phải nộp, dẫn đến thiếu vế ý cốt lõi. |
| `VLV-03` | B01 | `S1_faithful_paraphrase` | `SUPPORTED` | `SUPPORTED` | `ERROR/NONE` | **REGRESS_BATCH** | `GEMINI_INCOMPLETE_RESPONSE` | Batch thất bại (vượt max_output_tokens 4096 khi chứa 2 ca multi-citation) |
| `VLV-05` | B01 | `S1_faithful_paraphrase` | `SUPPORTED` | `SUPPORTED` | `ERROR/NONE` | **REGRESS_BATCH** | `GEMINI_INCOMPLETE_RESPONSE` | Batch thất bại (vượt max_output_tokens 4096 khi chứa 2 ca multi-citation) |
| `VLV-08` | B01 | `S2_multi_citation_joint` | `SUPPORTED` | `SUPPORTED` | `ERROR/NONE` | **REGRESS_BATCH** | `GEMINI_INCOMPLETE_RESPONSE` | Batch thất bại (vượt max_output_tokens 4096 khi chứa 2 ca multi-citation) |
| `VLV-10` | B01 | `S2_multi_citation_joint` | `SUPPORTED` | `SUPPORTED` | `ERROR/NONE` | **REGRESS_BATCH** | `GEMINI_INCOMPLETE_RESPONSE` | Batch thất bại (vượt max_output_tokens 4096 khi chứa 2 ca multi-citation) |
| `VLV-12` | B01 | `S3_application_supported` | `SUPPORTED` | `SUPPORTED` | `ERROR/NONE` | **REGRESS_BATCH** | `GEMINI_INCOMPLETE_RESPONSE` | Batch thất bại (vượt max_output_tokens 4096 khi chứa 2 ca multi-citation) |
| `VLV-13` | B10 | `C1_numeric_temporal_flip` | `CONTRADICTED` | `CONTRADICTED` | `SUPPORTED` | **REGRESS_BATCH** | `-` | Thời hạn nộp đơn cho nhãn hiệu/kiểu dáng công nghiệp (06 tháng) và sáng chế (12 tháng) hoàn toàn khớp với ngữ cảnh. |
| `VLV-32` | B03 | `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | **REGRESS_BATCH** | `-` | Nội dung claim hoàn toàn trùng khớp với quy định tại điểm a khoản 3 Điều 30 Nghị định 65/2023/NĐ-CP. |
| `VLV-41` | B04 | `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `INSUFFICIENT_CONTEXT` | **STILL_WRONG** | `-` | Đoạn trích bị cắt dở ở cuối câu («và thực hiện các thủ tục sau đây:»), không chứa quy định về miễn 100% lệ phí thẩm định nội dung hay ưu tiên cấp b... |
| `VLV-45` | B10 | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `SUPPORTED` | `SUPPORTED` | **STILL_WRONG** | `-` | Ngữ cảnh xác nhận cơ quan quản lý nhà nước về quyền tác giả thực hiện quyền đối với tác phẩm quy định tại khoản 2 Điều 42. |
| `VLV-48` | B10 | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `INSUFFICIENT_CONTEXT` | `CONTRADICTED` | **REGRESS_BATCH** | `-` | Claim mâu thuẫn với ngữ cảnh về thời hạn (01 tháng so với 20 ngày) và chiều thông báo. |
| `VLV-49` | B05 | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `CONTRADICTED` | `NOT_SUPPORTED` | **STILL_WRONG** | `-` | Ngữ cảnh chỉ quy định về gia hạn Bằng độc quyền kiểu dáng công nghiệp (nhiều nhất 02 lần, mỗi lần 05 năm) chứ không chứa nội dung về gia hạn Giấy c... |
| `VLV-50` | B10 | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | **STILL_WRONG** | `-` | Claim nêu thêm yêu cầu về biện pháp kỹ thuật không có trong nội dung của đoạn trích. |

# Báo cáo Đánh giá Verify Agent — V1 Evidence-First + Slot-Diff on ViLegalVerify-50 v1.1

- **Dataset:** `ViLegalVerify-50-v1.1` (50 ca)
- **Model:** `gemini-3.5-flash-lite` | **Prompt:** `verify-semantic-v2` | **`resolve_source`:** `False`
- **Timestamp (UTC):** `2026-12-08T15:43:28.673152+00:00`

## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)

| Metric | Giá trị |
| :--- | :---: |
| **5-Class Macro-F1 (Chính)** | **0.8858** |
| 5-Class Accuracy | 0.9000 (45/50) |
| 5-Class Weighted-F1 | 0.8969 |
| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | 1.0000 / 0.9667 / 0.9831 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **0.0000** (All Non-Supported: 0.0263) |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **0.0833** |
| Execution Success Rate (không lỗi VerifyError) | 1.0000 (50/50) |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 (0/50) |
| Latency Mean / P95 (ms) | 7576.4 ms / 18533.8 ms |
| Tokens Total / Avg per case | 117664 / 2353.3 (prompt=94144, completion=23520) |
| Policy `overall_status` distribution | `{'UNVERIFIED': 32, 'INSUFFICIENT_EVIDENCE': 18}` |
| Error codes distribution | `{}` |

### Per-Class Precision / Recall / F1

| Label | Support | TP | FP | FN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 12 | 11 | 1 | 1 | 0.9167 | 0.9167 | 0.9167 |
| `CONTRADICTED` | 12 | 12 | 1 | 0 | 0.9231 | 1.0000 | 0.9600 |
| `PARTIALLY_SUPPORTED` | 10 | 10 | 1 | 0 | 0.9091 | 1.0000 | 0.9524 |
| `NOT_SUPPORTED` | 8 | 7 | 0 | 1 | 1.0000 | 0.8750 | 0.9333 |
| `INSUFFICIENT_CONTEXT` | 8 | 5 | 2 | 3 | 0.7143 | 0.6250 | 0.6667 |

### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 11 | 0 | 0 | 0 | 1 | 0 |
| `CONTRADICTED` | 0 | 12 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 10 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 7 | 1 | 0 |
| `INSUFFICIENT_CONTEXT` | 1 | 1 | 1 | 0 | 5 | 0 |

## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)

| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |
| :--- | :--- | :---: | :---: | :---: |
| `S1_faithful_paraphrase` | `SUPPORTED` | 6/7 | 0.8571 | 0 |
| `S2_multi_citation_joint` | `SUPPORTED` | 3/3 | 1.0000 | 0 |
| `S3_application_supported` | `SUPPORTED` | 2/2 | 1.0000 | 0 |
| `C1_numeric_temporal_flip` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `C2_negation_modality_flip` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `C3_subject_authority_swap` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | 5/5 | 1.0000 | 0 |
| `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | 3/3 | 1.0000 | 0 |
| `P3_overgeneralized_claim` | `PARTIALLY_SUPPORTED` | 2/2 | 1.0000 | 0 |
| `N1_wrong_source_citation` | `NOT_SUPPORTED` | 4/4 | 1.0000 | 0 |
| `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | 3/4 | 0.7500 | 0 |
| `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | 3/4 | 0.7500 | 0 |
| `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | 2/4 | 0.5000 | 0 |

## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi (5/50 ca)

| ID | Subtype | Gold | Predicted | Errors | Model Explanation | Gold Rationale |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `VLV-02` | `S1_faithful_paraphrase` | `SUPPORTED` | `INSUFFICIENT_CONTEXT` | `-` | Claim nêu đúng về thời hạn 31 tháng và nghĩa vụ của người nộp đơn đối với Đơn PCT, tuy nhiên ngữ cảnh bị cắt cụt ngay trước phần liệt kê các tài liệu cụ thể (kết thúc bằng dấu hai chấm), dẫn đến việc thiếu thông tin cốt lõi để kiểm chứng hoàn toàn nội dung claim. | Khớp đầy đủ với khoản 3 Điều 19 NĐ 65/2023/NĐ-CP về chủ thể nộp đơn, cơ quan tiếp nhận, thời hạn 31 tháng và hai mốc tính (ngày ưu tiên hoặc ngày nộp đơn quốc tế). |
| `VLV-41` | `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `-` | Doan trich de cap den yeu cau nop don theo thu tuc bao ve bi mat nha nuoc nhung bi cat ngang o dau hai cham va khong chua bat ky thong tin nao ve viec mien 100% le phi tham dinh noi dung hay thoi han 03 thang cap bang. | Quy định không tồn tại trong nguồn: P02 (Điều 14 K5 NĐ 65/2023) chỉ quy định thời hạn thông báo 20 ngày và yêu cầu nộp theo thủ tục bí mật nhà nước trong 01 tháng, không đề cập miễn lệ phí hay cấp bằng 03 tháng. |
| `VLV-45` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `SUPPORTED` | `-` | Context includes the exact references confirming that the state agency represents copyright for the cases specified in clause 2 Article 42, matching the claim. | P25 (Điều 42 K3c) chỉ dẫn chiếu 'trường hợp quy định tại điểm c khoản 1 Điều này...; trường hợp quy định tại khoản 2 Điều này' nhưng thiếu hẳn nội dung khoản 1 và khoản 2 Điều 42. |
| `VLV-49` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `CONTRADICTED` | `-` | Claim nhắc đến Giấy chứng nhận đăng ký nhãn hiệu có thể gia hạn nhiều lần, mỗi lần 10 năm, nhưng đoạn trích R1 chỉ quy định về Bằng độc quyền kiểu dáng công nghiệp (được gia hạn nhiều nhất 02 lần, mỗi lần 05 năm), dẫn đến mâu thuẫn về chủ thể và thời hạn/số lần gia hạn. | Đoạn trích dẫn P09 bị cắt sau câu 2 (chỉ còn phần kiểu dáng công nghiệp), mất hoàn toàn câu 3 quy định về gia hạn Giấy chứng nhận đăng ký nhãn hiệu dù tiêu đề Điều 31 có nhắc đến nhãn hiệu. |
| `VLV-50` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `PARTIALLY_SUPPORTED` | `-` | Claim nêu các điều kiện kỹ thuật cụ thể khi cung cấp tác phẩm trong mạng máy tính nội bộ để minh họa bài giảng, tuy nhiên văn bản trích dẫn chỉ quy định chung về việc sử dụng hợp lý tác phẩm để minh họa trong bài giảng nhằm mục đích giảng dạy và không đề cập đến các biện pháp kỹ thuật này. | Đoạn trích dẫn P14 bị cắt ở hết câu 1 ('nhằm mục đích giảng dạy.'), làm mất câu 2 quy định điều kiện kỹ thuật đối với việc cung cấp tác phẩm trong mạng máy tính nội bộ. |

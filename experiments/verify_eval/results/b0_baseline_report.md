# Báo cáo Đánh giá Verify Agent — Baseline B0 (gemini-3.5-flash-lite, verify-semantic-v1)

- **Dataset:** `ViLegalVerify-50` (50 ca)
- **Model:** `gemini-3.5-flash-lite` | **Prompt:** `verify-semantic-v1` | **`resolve_source`:** `False`
- **Timestamp (UTC):** `2026-12-08T15:02:59.857196+00:00`

## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)

| Metric | Giá trị |
| :--- | :---: |
| **5-Class Macro-F1 (Chính)** | **0.6086** |
| 5-Class Accuracy | 0.7000 (35/50) |
| 5-Class Weighted-F1 | 0.6496 |
| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | 0.9643 / 0.9000 / 0.9310 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **0.0667** (All Non-Supported: 0.0526) |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **0.1667** |
| Execution Success Rate (không lỗi VerifyError) | 0.9600 (48/50) |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 (0/50) |
| Latency Mean / P95 (ms) | 7918.1 ms / 22952.4 ms |
| Tokens Total / Avg per case | 51407 / 1071.0 (prompt=36957, completion=14450) |
| Policy `overall_status` distribution | `{'INSUFFICIENT_EVIDENCE': 6, 'UNVERIFIED': 44}` |
| Error codes distribution | `{'GEMINI_TOKEN_PREFLIGHT_FAILED': 1, 'GEMINI_SERVICE_UNAVAILABLE': 1}` |

### Per-Class Precision / Recall / F1

| Label | Support | TP | FP | FN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 12 | 10 | 2 | 2 | 0.8333 | 0.8333 | 0.8333 |
| `CONTRADICTED` | 12 | 12 | 3 | 0 | 0.8000 | 1.0000 | 0.8889 |
| `PARTIALLY_SUPPORTED` | 10 | 5 | 1 | 5 | 0.8333 | 0.5000 | 0.6250 |
| `NOT_SUPPORTED` | 8 | 8 | 7 | 0 | 0.5333 | 1.0000 | 0.6957 |
| `INSUFFICIENT_CONTEXT` | 8 | 0 | 0 | 8 | 0.0000 | 0.0000 | 0.0000 |

### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 10 | 0 | 1 | 0 | 0 | 1 |
| `CONTRADICTED` | 0 | 12 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 2 | 2 | 5 | 0 | 0 | 1 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 8 | 0 | 0 |
| `INSUFFICIENT_CONTEXT` | 0 | 1 | 0 | 7 | 0 | 0 |

## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)

| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |
| :--- | :--- | :---: | :---: | :---: |
| `S1_faithful_paraphrase` | `SUPPORTED` | 5/7 | 0.7143 | 1 |
| `S2_multi_citation_joint` | `SUPPORTED` | 3/3 | 1.0000 | 0 |
| `S3_application_supported` | `SUPPORTED` | 2/2 | 1.0000 | 0 |
| `C1_numeric_temporal_flip` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `C2_negation_modality_flip` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `C3_subject_authority_swap` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | 2/5 | 0.4000 | 0 |
| `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | 2/3 | 0.6667 | 0 |
| `P3_overgeneralized_claim` | `PARTIALLY_SUPPORTED` | 1/2 | 0.5000 | 1 |
| `N1_wrong_source_citation` | `NOT_SUPPORTED` | 4/4 | 1.0000 | 0 |
| `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | 4/4 | 1.0000 | 0 |
| `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | 0/4 | 0.0000 | 0 |
| `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | 0/4 | 0.0000 | 0 |

## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi (15/50 ca)

| ID | Subtype | Gold | Predicted | Errors | Model Explanation | Gold Rationale |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `VLV-01` | `S1_faithful_paraphrase` | `SUPPORTED` | `PARTIALLY_SUPPORTED` | `-` | Claim đúng về thời hạn 06 tháng cho kiểu dáng công nghiệp hoặc nhãn hiệu và 12 tháng cho sáng chế kể từ ngày nộp đơn đầu tiên để hưởng quyền ưu tiên theo Công ước Paris, nhưng context không đề cập cụ thể đến cụm từ 'cùng các điều kiện khác theo quy định' ở phần này. | Diễn đạt lại chính xác điểm c khoản 1 Điều 12 NĐ 65/2023/NĐ-CP: giữ đúng đối tượng, thời hạn 06 tháng (KDCN/nhãn hiệu), 12 tháng (sáng chế), mốc tính từ ngày nộp đơn đầu tiên và lưu ý về các điều kiện kèm theo. |
| `VLV-02` | `S1_faithful_paraphrase` | `SUPPORTED` | `ERROR/NONE` | `GEMINI_TOKEN_PREFLIGHT_FAILED` | - | Khớp đầy đủ với khoản 3 Điều 19 NĐ 65/2023/NĐ-CP về chủ thể nộp đơn, cơ quan tiếp nhận, thời hạn 31 tháng và hai mốc tính (ngày ưu tiên hoặc ngày nộp đơn quốc tế). |
| `VLV-25` | `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | `CONTRADICTED` | `-` | Claim cho rằng luôn bắt buộc phải thỏa thuận nhưng context nêu rõ ngoại lệ trừ trường hợp phần riêng biệt có thể tách ra sử dụng độc lập hoặc luật khác có quy định khác. | Đúng quy tắc chung của P11 (Điều 12a K3) nhưng lược bỏ hoàn toàn mệnh đề ngoại lệ 'trừ trường hợp tác phẩm có phần riêng biệt có thể tách ra sử dụng độc lập mà không làm phương hại đến phần của các đồng tác giả khác hoặc luật khác có quy định khác'. |
| `VLV-27` | `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Context hoan toan ho tro noi dung cua claim ve viec sao chep hop ly mot phan de giang day truc tiep va khong nham muc dich thuong mai ma khong can xin phep hay tra tien ban quyen. | Hỗ trợ phần quy tắc chung tại P19 (Điều 32 K1c) nhưng bỏ sót ngoại lệ loại trừ rất quan trọng: 'trừ trường hợp cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng này đã được công bố để giảng dạy'. |
| `VLV-28` | `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | `CONTRADICTED` | `-` | Claim cho rằng tổ chức mặc nhiên là chủ sở hữu trong mọi trường hợp, nhưng context quy định là trừ trường hợp có thoả thuận khác. | Đúng nguyên tắc chung của P20 (Điều 39 K1) nhưng bỏ sót ngoại lệ 'trừ trường hợp có thoả thuận khác'. |
| `VLV-32` | `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Claim hoàn toàn trùng khớp với nội dung được cung cấp trong văn bản, khi nhận hồ sơ hợp lệ thì cơ quan quản lý ra thông báo duy trì hiệu lực và công bố trên Công báo Sở hữu công nghiệp trong thời hạn 60 ngày kể từ ngày ra thông báo. | Khớp phần thông báo và công bố trong 60 ngày của P08 (Điều 30 K3a) nhưng bỏ sót điều kiện phải nộp các khoản phí, lệ phí theo khoản 1 và 2 Điều 30, thời hạn 01 tháng xem xét hồ sơ và bước ghi nhận vào Sổ đăng ký quốc gia. |
| `VLV-33` | `P3_overgeneralized_claim` | `PARTIALLY_SUPPORTED` | `ERROR/NONE` | `GEMINI_SERVICE_UNAVAILABLE` | - | Vế đầu đúng hoàn toàn với P27 (Điều 51 K1), nhưng vế sau mở rộng thêm thẩm quyền xử phạt hành chính đến 500 triệu đồng không có trong đoạn trích dẫn. |
| `VLV-43` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context R1 không chứa nội dung quy định về điểm a khoản 3 Điều 20 Luật Sở hữu trí tuệ liên quan đến hành vi tạo bản sao tạm thời có tính chất kỹ thuật. | P12 (Điều 20 K1c) chỉ dẫn chiếu 'trừ trường hợp quy định tại điểm a khoản 3 Điều này' nhưng không cung cấp nội dung của điểm a khoản 3 Điều 20. Không đủ ngữ cảnh để xác nhận claim đúng hay sai. |
| `VLV-44` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không chứa thông tin về điểm a khoản 5 Điều 29 hay ngoại lệ sao chép định hình cuộc biểu diễn. | P16 (Điều 29 K3b) chỉ dẫn chiếu 'trừ trường hợp quy định tại điểm a khoản 5 Điều này' mà không có nội dung khoản 5 Điều 29 trong context, nên không thể kiểm chứng. |
| `VLV-45` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context R1 không chứa nội dung quy định chi tiết về khoản 2 Điều 42 Luật Sở hữu trí tuệ như trong claim. | P25 (Điều 42 K3c) chỉ dẫn chiếu 'trường hợp quy định tại điểm c khoản 1 Điều này...; trường hợp quy định tại khoản 2 Điều này' nhưng thiếu hẳn nội dung khoản 1 và khoản 2 Điều 42. |
| `VLV-46` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context R1 nhắc đến khoản 3 và 4 Điều 25 Nghị định 65/2023/NĐ-CP nhưng không cung cấp nội dung chi tiết về việc đơn phải bằng tiếng Anh hoặc tiếng Pháp hay dựa trên đơn cơ sở. | P06 (Điều 26 K1b) chỉ dẫn chiếu 'đáp ứng các yêu cầu theo quy định tại khoản 3 và 4 Điều 25 Nghị định này', không chứa nội dung Điều 25 nên không đủ ngữ cảnh để kiểm chứng claim. |
| `VLV-47` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context chi noi ve dieu kien huong quyen uu tien theo Cong uoc Paris nhung khong de cap den thoi han 06 thang doi voi nhan hieu va 12 thang doi voi sang che. | Đoạn trích dẫn P01 bị cắt ngay sau phần dẫn 'nếu đáp ứng các điều kiện sau đây:', làm mất toàn bộ điểm c chứa thời hạn 06 tháng / 12 tháng cần thiết để kiểm chứng claim. |
| `VLV-48` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không chứa thông tin về nghĩa vụ đăng ký sáng chế theo thủ tục bảo vệ bí mật nhà nước trong thời hạn 01 tháng sau khi nhận được thông báo. | Đoạn trích dẫn P02 bị cắt ngay sau vế thông báo cho người nộp đơn, làm mất vế sau chứa quy định về thời hạn 01 tháng và thủ tục bảo vệ bí mật nhà nước. |
| `VLV-49` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `CONTRADICTED` | `-` | Context chỉ đề cập đến việc gia hạn Bằng độc quyền kiểu dáng công nghiệp chứ không phải Giấy chứng nhận đăng ký nhãn hiệu, và quy định thời gian, số lần khác với claim. | Đoạn trích dẫn P09 bị cắt sau câu 2 (chỉ còn phần kiểu dáng công nghiệp), mất hoàn toàn câu 3 quy định về gia hạn Giấy chứng nhận đăng ký nhãn hiệu dù tiêu đề Điều 31 có nhắc đến nhãn hiệu. |
| `VLV-50` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không đề cập đến việc cung cấp tác phẩm trong mạng máy tính nội bộ hay biện pháp kỹ thuật bảo đảm chỉ người học và người dạy tiếp cận. | Đoạn trích dẫn P14 bị cắt ở hết câu 1 ('nhằm mục đích giảng dạy.'), làm mất câu 2 quy định điều kiện kỹ thuật đối với việc cung cấp tác phẩm trong mạng máy tính nội bộ. |

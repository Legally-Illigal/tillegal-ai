# Báo cáo Đánh giá Verify Agent — Baseline B0 on ViLegalVerify-50 v1.1

- **Dataset:** `ViLegalVerify-50-v1.1` (50 ca)
- **Model:** `gemini-3.5-flash-lite` | **Prompt:** `verify-semantic-v1` | **`resolve_source`:** `False`
- **Timestamp (UTC):** `2026-12-08T15:35:56.255686+00:00`

## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)

| Metric | Giá trị |
| :--- | :---: |
| **5-Class Macro-F1 (Chính)** | **0.6725** |
| 5-Class Accuracy | 0.7800 (39/50) |
| 5-Class Weighted-F1 | 0.7202 |
| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | 1.0000 / 0.9000 / 0.9474 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **0.1000** (All Non-Supported: 0.0789) |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **0.0000** |
| Execution Success Rate (không lỗi VerifyError) | 1.0000 (50/50) |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 (0/50) |
| Latency Mean / P95 (ms) | 7753.7 ms / 14805.2 ms |
| Tokens Total / Avg per case | 54314 / 1086.3 (prompt=38414, completion=15900) |
| Policy `overall_status` distribution | `{'UNVERIFIED': 42, 'INSUFFICIENT_EVIDENCE': 8}` |
| Error codes distribution | `{}` |

### Per-Class Precision / Recall / F1

| Label | Support | TP | FP | FN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 12 | 12 | 3 | 0 | 0.8000 | 1.0000 | 0.8889 |
| `CONTRADICTED` | 12 | 12 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| `PARTIALLY_SUPPORTED` | 10 | 7 | 1 | 3 | 0.8750 | 0.7000 | 0.7778 |
| `NOT_SUPPORTED` | 8 | 8 | 7 | 0 | 0.5333 | 1.0000 | 0.6957 |
| `INSUFFICIENT_CONTEXT` | 8 | 0 | 0 | 8 | 0.0000 | 0.0000 | 0.0000 |

### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 12 | 0 | 0 | 0 | 0 | 0 |
| `CONTRADICTED` | 0 | 12 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 3 | 0 | 7 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 8 | 0 | 0 |
| `INSUFFICIENT_CONTEXT` | 0 | 0 | 1 | 7 | 0 | 0 |

## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)

| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |
| :--- | :--- | :---: | :---: | :---: |
| `S1_faithful_paraphrase` | `SUPPORTED` | 7/7 | 1.0000 | 0 |
| `S2_multi_citation_joint` | `SUPPORTED` | 3/3 | 1.0000 | 0 |
| `S3_application_supported` | `SUPPORTED` | 2/2 | 1.0000 | 0 |
| `C1_numeric_temporal_flip` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `C2_negation_modality_flip` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `C3_subject_authority_swap` | `CONTRADICTED` | 4/4 | 1.0000 | 0 |
| `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | 4/5 | 0.8000 | 0 |
| `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | 1/3 | 0.3333 | 0 |
| `P3_overgeneralized_claim` | `PARTIALLY_SUPPORTED` | 2/2 | 1.0000 | 0 |
| `N1_wrong_source_citation` | `NOT_SUPPORTED` | 4/4 | 1.0000 | 0 |
| `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | 4/4 | 1.0000 | 0 |
| `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | 0/4 | 0.0000 | 0 |
| `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | 0/4 | 0.0000 | 0 |

## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi (11/50 ca)

| ID | Subtype | Gold | Predicted | Errors | Model Explanation | Gold Rationale |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `VLV-27` | `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Context hỗ trợ đầy đủ nội dung claim về việc cá nhân được sao chép hợp lý một phần cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng đã công bố để giảng dạy trực tiếp và không nhằm mục đích thương mại mà không phải xin phép hay trả tiền bản quyền, chỉ cần thông tin về đối tượng đó. | Hỗ trợ phần quy tắc chung tại P19 (Điều 32 K1c) nhưng bỏ sót ngoại lệ loại trừ rất quan trọng: 'trừ trường hợp cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng này đã được công bố để giảng dạy'. |
| `VLV-31` | `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Context hoàn tàn hỗ trợ mọi nội dung của claim về quyền của tổ chủc đáp ứng điều kiện của Chính phủ trong việc phân phối hoặc truyền đạt bản sao dướng định dạng dễ tiếp cận tối ngường khuyết tật ở nước ngoài theo điều ước quốc tế mà Việt Nam là thành viân mà không cần sự cho phép của chủ sở hủu quyền tác giả. | Đúng phần đầu của P15 (Điều 25a K4) nhưng lược bỏ điều kiện bắt buộc: trước khi phân phối/truyền đạt, tổ chức không biết hoặc không có cơ sở để biết bản sao sẽ được sử dụng cho bất cứ đối tượng nào khác ngoài người khuyết tật. |
| `VLV-32` | `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Context xác nhận rằng khi nhận được hồ sơ yêu cầu duy trì hiệu lực văn bằng bảo hộ hợp lệ, cơ quan quản lý nhà nước ra thông báo duy trì hiệu lực và công bố trên Công báo Sở hữu công nghiệp trong thời hạn 60 ngày kể từ ngày ra thông báo. | Khớp phần thông báo và công bố trong 60 ngày của P08 (Điều 30 K3a) nhưng bỏ sót điều kiện phải nộp các khoản phí, lệ phí theo khoản 1 và 2 Điều 30, thời hạn 01 tháng xem xét hồ sơ và bước ghi nhận vào Sổ đăng ký quốc gia. |
| `VLV-43` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không cung cấp thông tin về điểm a khoản 3 Điều 20 Luật Sở hữu trí tuệ liên quan đến hành vi tạo bản sao tạm thời có tính chất kỹ thuật mà chỉ đề cập đến điểm c khoản 1 Điều 20. | P12 (Điều 20 K1c) chỉ dẫn chiếu 'trừ trường hợp quy định tại điểm a khoản 3 Điều này' nhưng không cung cấp nội dung của điểm a khoản 3 Điều 20. Không đủ ngữ cảnh để xác nhận claim đúng hay sai. |
| `VLV-44` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không cung cấp thông tin về ngoại lệ tại điểm a khoản 5 Điều 29 mà chỉ nhắc đến điểm a khoản 5 Điều này như một ngoại lệ cho quyền tài sản. | P16 (Điều 29 K3b) chỉ dẫn chiếu 'trừ trường hợp quy định tại điểm a khoản 5 Điều này' mà không có nội dung khoản 5 Điều 29 trong context, nên không thể kiểm chứng. |
| `VLV-45` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context R1 de cap den Dieu 42 Khoản 3 Điểm c nhung khong co noi dung nao xac dinh tac pham khuyết danh thuoc truong hop Nha nuoc la chu so huu theo khoan 2. | P25 (Điều 42 K3c) chỉ dẫn chiếu 'trường hợp quy định tại điểm c khoản 1 Điều này...; trường hợp quy định tại khoản 2 Điều này' nhưng thiếu hẳn nội dung khoản 1 và khoản 2 Điều 42. |
| `VLV-46` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context chi nhac den viec tham dinh don co dap ung yeu cau tai khoan 3 va 4 Dieu 25 hay khong, nhung khong cung cấp noi dung chi tiet cua cac khoan do ve ngon ngu hoac don co so. | P06 (Điều 26 K1b) chỉ dẫn chiếu 'đáp ứng các yêu cầu theo quy định tại khoản 3 và 4 Điều 25 Nghị định này', không chứa nội dung Điều 25 nên không đủ ngữ cảnh để kiểm chứng claim. |
| `VLV-47` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `PARTIALLY_SUPPORTED` | `-` | Context xác nhận về việc yêu cầu hưởng quyền ưu tiên theo Công ước Paris cho sáng chế, kiểu dáng công nghiệp, nhãn hiệu, nhưng không chứa thông tin về thời hạn 06 tháng đối với nhãn hiệu và 12 tháng đối với sáng chế. | Đoạn trích dẫn P01 bị cắt ngay sau phần dẫn 'nếu đáp ứng các điều kiện sau đây:', làm mất toàn bộ điểm c chứa thời hạn 06 tháng / 12 tháng cần thiết để kiểm chứng claim. |
| `VLV-48` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không đề cập đến việc người nộp đơn phải đăng ký sáng chế theo thủ tục bảo vệ bí mật nhà nước trong thời hạn 01 tháng. | Đoạn trích dẫn P02 bị cắt ngay sau vế thông báo cho người nộp đơn, làm mất vế sau chứa quy định về thời hạn 01 tháng và thủ tục bảo vệ bí mật nhà nước. |
| `VLV-49` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context chi noi ve viec gia han Bang doc quyen kieu dang cong nghiep ma khong chua thong tin ve Giay chung nhan dang ky nhan hieu. | Đoạn trích dẫn P09 bị cắt sau câu 2 (chỉ còn phần kiểu dáng công nghiệp), mất hoàn toàn câu 3 quy định về gia hạn Giấy chứng nhận đăng ký nhãn hiệu dù tiêu đề Điều 31 có nhắc đến nhãn hiệu. |
| `VLV-50` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context R1 không đề cập đến việc phải có các biện pháp kỹ thuật bảo đảm chỉ người học và người dạy trong buổi học đó có thể tiếp cận tác phẩm khi sử dụng tác phẩm để minh họa bài giảng trong mạng máy tính nội bộ. | Đoạn trích dẫn P14 bị cắt ở hết câu 1 ('nhằm mục đích giảng dạy.'), làm mất câu 2 quy định điều kiện kỹ thuật đối với việc cung cấp tác phẩm trong mạng máy tính nội bộ. |

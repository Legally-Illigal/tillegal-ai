# Báo cáo Đánh giá Verify Agent — Hard-30 Blind Eval: B0 (verify-semantic-v1)

- **Dataset:** `ViLegalVerify-Hard-30` (30 ca)
- **Model:** `gemini-3.5-flash-lite` | **Prompt:** `verify-semantic-v1` | **`resolve_source`:** `False`
- **Timestamp (UTC):** `2026-12-09T07:23:13.668523+00:00`

## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)

| Metric | Giá trị |
| :--- | :---: |
| **5-Class Macro-F1 (Chính)** | **0.6058** |
| 5-Class Accuracy | 0.7000 (21/30) |
| 5-Class Weighted-F1 | 0.6366 |
| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | 1.0000 / 0.8421 / 0.9143 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **0.1579** (All Non-Supported: 0.2083) |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **0.0000** |
| Execution Success Rate (không lỗi VerifyError) | 1.0000 (30/30) |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 (0/30) |
| Latency Mean / P95 (ms) | 4652.8 ms / 11744.8 ms |
| Tokens Total / Avg per case | 35781 / 1192.7 (prompt=25870, completion=9911) |
| Policy `overall_status` distribution | `{'UNVERIFIED': 26, 'INSUFFICIENT_EVIDENCE': 4}` |
| Error codes distribution | `{}` |

### Per-Class Precision / Recall / F1

| Label | Support | TP | FP | FN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 6 | 6 | 5 | 0 | 0.5455 | 1.0000 | 0.7059 |
| `CONTRADICTED` | 7 | 6 | 0 | 1 | 1.0000 | 0.8571 | 0.9231 |
| `PARTIALLY_SUPPORTED` | 6 | 3 | 1 | 3 | 0.7500 | 0.5000 | 0.6000 |
| `NOT_SUPPORTED` | 6 | 6 | 3 | 0 | 0.6667 | 1.0000 | 0.8000 |
| `INSUFFICIENT_CONTEXT` | 5 | 0 | 0 | 5 | 0.0000 | 0.0000 | 0.0000 |

### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 6 | 0 | 0 | 0 | 0 | 0 |
| `CONTRADICTED` | 0 | 6 | 1 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 3 | 0 | 3 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 6 | 0 | 0 |
| `INSUFFICIENT_CONTEXT` | 2 | 0 | 0 | 3 | 0 | 0 |

## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)

| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |
| :--- | :--- | :---: | :---: | :---: |
| `HS1_deep_paraphrase` | `SUPPORTED` | 3/3 | 1.0000 | 0 |
| `HS2_multi_citation_joint` | `SUPPORTED` | 2/2 | 1.0000 | 0 |
| `HS3_application_hard` | `SUPPORTED` | 1/1 | 1.0000 | 0 |
| `HC1_compound_embedded_error` | `CONTRADICTED` | 2/3 | 0.6667 | 0 |
| `HC2_role_direction_swap` | `CONTRADICTED` | 2/2 | 1.0000 | 0 |
| `HC3_cross_clause_conflation` | `CONTRADICTED` | 2/2 | 1.0000 | 0 |
| `HP1_nested_exception_omission` | `PARTIALLY_SUPPORTED` | 2/3 | 0.6667 | 0 |
| `HP2_multi_condition_partial` | `PARTIALLY_SUPPORTED` | 1/3 | 0.3333 | 0 |
| `HN1_same_doc_hard_negative` | `NOT_SUPPORTED` | 4/4 | 1.0000 | 0 |
| `HN2_plausible_fabrication` | `NOT_SUPPORTED` | 2/2 | 1.0000 | 0 |
| `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | 0/3 | 0.0000 | 0 |
| `HI2_clean_truncation` | `INSUFFICIENT_CONTEXT` | 0/2 | 0.0000 | 0 |

## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi (9/30 ca)

| ID | Subtype | Gold | Predicted | Errors | Model Explanation | Gold Rationale |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `VLV-H09` | `HC1_compound_embedded_error` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `-` | Claim được hỗ trợ về chủ thể, hành vi và thủ tục nhưng mâu thuẫn về thời hạn xử lý hồ sơ (claim nêu 15 ngày, trong khi văn bản quy định 30 ngày). | Mệnh đề dài khớp chính xác đối tượng, căn cứ Điều 25a Luật SHTT và cơ quan có thẩm quyền tại điểm a khoản 4 Điều 30 NĐ 17/2023/NĐ-CP, nhưng cài sai số liệu thời hạn ở cuối câu: 'sau 15 ngày' trái ngược với quy định 'Sau 30 ngày'. |
| `VLV-H16` | `HP1_nested_exception_omission` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Claim hoàn toàn phù hợp với nội dung được cung cấp trong văn bản pháp luật tại R1. | Nêu đúng quy tắc tự xác nhận ở câu đầu điểm a khoản 1 Điều 9 TT 06/VBHN-BKHCN nhưng lược bỏ trường hợp đặc thù bắt buộc ở câu sau: 'Trường hợp pháp luật quy định văn bản cần phải được công chứng hoặc chứng thực thì phải được thực hiện theo quy định đó'. |
| `VLV-H17` | `HP2_multi_condition_partial` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Context xác nhận việc sao chép tác phẩm lưu trữ để bảo quản trong hoạt động thư viện không nhằm mục đích thương mại theo điểm e khoản 1 Điều 25 Luật Sở hữu trí tuệ được thực hiện với số lượng không quá ba bản. | Đúng định mức không quá ba bản tại khoản 1 Điều 29 NĐ 17/2023/NĐ-CP nhưng bỏ sót cả hai điều kiện bắt buộc đi kèm: phải đánh dấu là bản sao lưu trữ và phải giới hạn đối tượng tiếp cận theo pháp luật về thư viện, lưu trữ. |
| `VLV-H18` | `HP2_multi_condition_partial` | `PARTIALLY_SUPPORTED` | `SUPPORTED` | `-` | Context hoan toan ho tro noi dung cua claim, bao gom ca dieu kien nop du phi, le phi duoc trinh bay trong context va claim nhac lai dung ve tai lieu chung minh kha thac thuong mai trong vong 12 thang. | Đúng điều kiện tại điểm b nhưng bỏ sót điều kiện tiên quyết bắt buộc tại khoản 1 Điều 26 TT 06/VBHN-BKHCN là người nộp đơn phải 'đã nộp đủ phí, lệ phí theo quy định' (và có đủ các tài liệu theo yêu cầu). |
| `VLV-H26` | `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context chỉ đề cập đến điểm b khoản 4 Điều 14 về thời hạn 15 ngày Cục Sở hữu trí tuệ ra quyết định từ chối khi hết thời hạn mà không có thông tin về thời hạn 02 tháng ở điểm a. | Dẫn chiếu chéo thật chưa được giải quyết: điểm b khoản 4 Điều 14 TT 06/VBHN-BKHCN chỉ dẫn chiếu 'thời hạn quy định tại điểm a khoản này', không chứa nội dung điểm a nên không thể kiểm chứng con số '02 tháng' từ ngữ cảnh hiện có. |
| `VLV-H27` | `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | `SUPPORTED` | `-` | Context xác nhận các cơ sở và thư viện thuộc điểm a, b, c, d, đ và e khoản 3 Điều 30 không nằm trong diện phải nộp hồ sơ xin chấp thuận như các tổ chức quy định tại điểm g khoản 3. | Dẫn chiếu chéo thật thiếu nội dung đích: điểm a khoản 4 Điều 30 NĐ 17/2023/NĐ-CP chỉ nhắc 'Tổ chức không thuộc các trường hợp quy định tại các điểm a, b, c, d, đ và e khoản 3 Điều này', nhưng không kèm nội dung khoản 3 nên không đủ ngữ cảnh xác nhận cơ sở giáo dục đặc biệt/thư viện công lập có thuộc danh sách đó hay không. |
| `VLV-H28` | `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | `SUPPORTED` | `-` | Context hoan toan ho tro noi dung claim rang tac gia dong thoi la chu so huu quyen tac gia doi voi tac pham kien truc duoc huong cac quyen nhan than quy dinh tai Dieu 19 va cac quyen tai san quy dinh tai Dieu 20 cua Luat So huu tri tue. | Dẫn chiếu ngoại văn bản chưa có trong ngữ cảnh: khoản 1 Điều 11 NĐ 17/2023/NĐ-CP chỉ dẫn chiếu chung đến 'các quyền nhân thân quy định tại Điều 19' và 'các quyền tài sản quy định tại Điều 20 của Luật Sở hữu trí tuệ', không liệt kê danh mục quyền cụ thể trong hai điều luật đó nên không đủ ngữ cảnh để kiểm chứng từ nguồn trích dẫn. |
| `VLV-H29` | `HI2_clean_truncation` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không đề cập đến yêu cầu về đại diện hợp pháp theo Điều 6 hay nghĩa vụ nộp kèm văn bản ủy quyền ban đầu khi giao dịch với Cục Sở hữu trí tuệ đối với người được ủy quyền lại. | Cắt sạch tại ranh giới câu hoàn chỉnh (hết đoạn 3, dấu chấm '.'; không có dấu hai chấm hay '...'): đoạn 1 của khoản 1 Điều 8 nêu rõ phạm vi 'bao gồm cả việc ủy quyền lại' và 'hướng dẫn tại Thông tư này', nhưng đoạn 4 quy định trực tiếp về điều kiện ủy quyền lại và nộp kèm văn bản ủy quyền ban đầu đã bị cắt khỏi ngữ cảnh. |
| `VLV-H30` | `HI2_clean_truncation` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `-` | Context không chứa nội dung đề cập đến quyền cấm hành vi xuyên tạc, sửa đổi, cắt xén gây phương hại đến danh dự và uy tín của tác giả đối với kịch bản hoặc tác phẩm âm nhạc theo khoản 2 Điều 10 Nghị định 17/2023/NĐ-CP. | Cắt sạch sau câu 1 hoàn chỉnh (dấu chấm '.', không có '...' hay ':'): tiêu đề dẫn đúng Điều 10 Khoản 2 về quyền tác giả đối với tác phẩm điện ảnh (cùng dẫn chiếu điểm d khoản 1 Điều 21 Luật SHTT), nhưng câu 2 quy định trực tiếp về tác giả/CSH kịch bản và tác phẩm âm nhạc đã bị cắt mất khỏi ngữ cảnh. |

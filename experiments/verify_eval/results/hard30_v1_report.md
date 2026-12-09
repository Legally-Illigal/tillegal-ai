# Báo cáo Đánh giá Verify Agent — Hard-30 Blind Eval: V1 (verify-semantic-v2 frozen)

- **Dataset:** `ViLegalVerify-Hard-30` (30 ca)
- **Model:** `gemini-3.5-flash-lite` | **Prompt:** `verify-semantic-v2` | **`resolve_source`:** `False`
- **Timestamp (UTC):** `2026-12-09T07:27:09.002092+00:00`

## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)

| Metric | Giá trị |
| :--- | :---: |
| **5-Class Macro-F1 (Chính)** | **0.8064** |
| 5-Class Accuracy | 0.8333 (25/30) |
| 5-Class Weighted-F1 | 0.8189 |
| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | 1.0000 / 0.9474 / 0.9730 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **0.0000** (All Non-Supported: 0.0833) |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **0.0000** |
| Execution Success Rate (không lỗi VerifyError) | 1.0000 (30/30) |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 (0/30) |
| Latency Mean / P95 (ms) | 5459.4 ms / 14449.3 ms |
| Tokens Total / Avg per case | 73478 / 2449.3 (prompt=59206, completion=14272) |
| Policy `overall_status` distribution | `{'UNVERIFIED': 21, 'INSUFFICIENT_EVIDENCE': 9}` |
| Error codes distribution | `{}` |

### Per-Class Precision / Recall / F1

| Label | Support | TP | FP | FN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 6 | 6 | 2 | 0 | 0.7500 | 1.0000 | 0.8571 |
| `CONTRADICTED` | 7 | 7 | 2 | 0 | 0.7778 | 1.0000 | 0.8750 |
| `PARTIALLY_SUPPORTED` | 6 | 6 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| `NOT_SUPPORTED` | 6 | 4 | 0 | 2 | 1.0000 | 0.6667 | 0.8000 |
| `INSUFFICIENT_CONTEXT` | 5 | 2 | 1 | 3 | 0.6667 | 0.4000 | 0.5000 |

### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 6 | 0 | 0 | 0 | 0 | 0 |
| `CONTRADICTED` | 0 | 7 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 6 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 1 | 0 | 4 | 1 | 0 |
| `INSUFFICIENT_CONTEXT` | 2 | 1 | 0 | 0 | 2 | 0 |

## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)

| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |
| :--- | :--- | :---: | :---: | :---: |
| `HS1_deep_paraphrase` | `SUPPORTED` | 3/3 | 1.0000 | 0 |
| `HS2_multi_citation_joint` | `SUPPORTED` | 2/2 | 1.0000 | 0 |
| `HS3_application_hard` | `SUPPORTED` | 1/1 | 1.0000 | 0 |
| `HC1_compound_embedded_error` | `CONTRADICTED` | 3/3 | 1.0000 | 0 |
| `HC2_role_direction_swap` | `CONTRADICTED` | 2/2 | 1.0000 | 0 |
| `HC3_cross_clause_conflation` | `CONTRADICTED` | 2/2 | 1.0000 | 0 |
| `HP1_nested_exception_omission` | `PARTIALLY_SUPPORTED` | 3/3 | 1.0000 | 0 |
| `HP2_multi_condition_partial` | `PARTIALLY_SUPPORTED` | 3/3 | 1.0000 | 0 |
| `HN1_same_doc_hard_negative` | `NOT_SUPPORTED` | 2/4 | 0.5000 | 0 |
| `HN2_plausible_fabrication` | `NOT_SUPPORTED` | 2/2 | 1.0000 | 0 |
| `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | 1/3 | 0.3333 | 0 |
| `HI2_clean_truncation` | `INSUFFICIENT_CONTEXT` | 1/2 | 0.5000 | 0 |

## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi (5/30 ca)

| ID | Subtype | Gold | Predicted | Errors | Model Explanation | Gold Rationale |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `VLV-H20` | `HN1_same_doc_hard_negative` | `NOT_SUPPORTED` | `CONTRADICTED` | `-` | Claim cho rằng cơ quan gửi thông báo nộp tiền bản quyền kèm dự tính tiền bản quyền, nhưng ngữ cảnh tại Điều 23 khoản 4 điểm a quy định cơ quan thực hiện việc đăng tải công khai nội dung đề nghị trên trang thông tin điện tử để tiếp tục thông báo tìm kiếm và nhận thông tin về chủ thể quyền. | Same-Document Hard Negative trong cùng NĐ 17/2023/NĐ-CP: nội dung thuộc Điều 22 (đại diện chủ sở hữu — gửi thông báo tiền bản quyền), nhưng trích dẫn gắn nhầm sang Điều 23 K4a (đại diện quản lý — đăng tải công khai tìm chủ thể quyền), trùng rất nhiều thuật ngữ chuyên ngành nhưng hoàn toàn không chứa quy định về tiền bản quyền. |
| `VLV-H23` | `HN1_same_doc_hard_negative` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `-` | Đoạn trích dẫn đề cập đến việc nộp đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp và đơn khiếu nại theo Điều 89 và Điều 119a của Luật Sở hữu trí tuệ nhưng nội dung kết thúc dở dang trước phần quy định chi tiết về hình thức nộp đơn (bằng giấy hay điện tử) được nêu trong claim. | Same-Document Hard Negative cực khó trong Chương I TT 06/VBHN-BKHCN: claim là quy định về hình thức giấy/điện tử (Điều 7 K1) nhưng citation là Điều 6 K1 liền kề (chỉ quy định chủ thể nộp đơn tự mình hoặc qua đại diện hợp pháp tại VN); trùng dày đặc cụm từ khóa ('đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp', 'đơn khiếu nại', 'Điều 89, 119a') nhưng không hề nhắc tới dạng giấy hay điện tử. |
| `VLV-H27` | `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | `SUPPORTED` | `-` | Context explicitly states that organizations not belonging to points a, b, c, d, d, and e of clause 3 must submit an application, which implies that the specified entities (educational institutions and public libraries serving persons with disabilities under those points) are excluded from this submission requirement, matching the claim. | Dẫn chiếu chéo thật thiếu nội dung đích: điểm a khoản 4 Điều 30 NĐ 17/2023/NĐ-CP chỉ nhắc 'Tổ chức không thuộc các trường hợp quy định tại các điểm a, b, c, d, đ và e khoản 3 Điều này', nhưng không kèm nội dung khoản 3 nên không đủ ngữ cảnh xác nhận cơ sở giáo dục đặc biệt/thư viện công lập có thuộc danh sách đó hay không. |
| `VLV-H28` | `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | `SUPPORTED` | `-` | Context khẳng định tác giả đồng thời là chủ sở hữu quyền tác giả đối với tác phẩm kiến trúc được hưởng các quyền nhân thân theo Điều 19 và các quyền tài sản theo Điều 20 của Luật Sở hữu trí tuệ. Claim đã liệt kê cụ thể các quyền này (quyền đặt tên, làm tác phẩm phái sinh, biểu diễn, sao chép) vốn thuộc phạm vi các quyền nhân thân và tài sản được dẫn chiếu, và ngữ cảnh hoàn toàn đủ điều kiện hỗ trợ. | Dẫn chiếu ngoại văn bản chưa có trong ngữ cảnh: khoản 1 Điều 11 NĐ 17/2023/NĐ-CP chỉ dẫn chiếu chung đến 'các quyền nhân thân quy định tại Điều 19' và 'các quyền tài sản quy định tại Điều 20 của Luật Sở hữu trí tuệ', không liệt kê danh mục quyền cụ thể trong hai điều luật đó nên không đủ ngữ cảnh để kiểm chứng từ nguồn trích dẫn. |
| `VLV-H30` | `HI2_clean_truncation` | `INSUFFICIENT_CONTEXT` | `CONTRADICTED` | `-` | Claim cho rằng tác giả và chủ sở hữu quyền tác giả đối với kịch bản, tác phẩm âm nhạc chỉ được quyền cấm hành vi xuyên tạc, sửa đổi, cắt xén gây phương hại đến danh dự và uy tín. Tuy nhiên, nội dung khoản 2 Điều 10 Nghị định 17/2023/NĐ-CP trong context quy định về việc biên kịch và đạo diễn không được lợi dụng quyền nhân thân để ngăn cản việc đặt tên, sửa đổi tác phẩm khi có thỏa thuận theo Luật Sở hữu trí tuệ, hoàn toàn mâu thuẫn với nội dung khẳng định trong claim. | Cắt sạch sau câu 1 hoàn chỉnh (dấu chấm '.', không có '...' hay ':'): tiêu đề dẫn đúng Điều 10 Khoản 2 về quyền tác giả đối với tác phẩm điện ảnh (cùng dẫn chiếu điểm d khoản 1 Điều 21 Luật SHTT), nhưng câu 2 quy định trực tiếp về tác giả/CSH kịch bản và tác phẩm âm nhạc đã bị cắt mất khỏi ngữ cảnh. |

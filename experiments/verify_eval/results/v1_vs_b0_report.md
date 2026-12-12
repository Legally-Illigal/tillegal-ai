# Báo cáo Đối chứng Thực nghiệm: `B_Lexical` vs `B0 (verify-semantic-v1)` vs `V1 (verify-semantic-v2)`

- **Dataset:** `ViLegalVerify-50-v1.1` (50 ca chuẩn hóa đóng băng `v1.1.0`)
- **Model (B0 & V1):** `gemini-3.5-flash-lite` | **`resolve_source`:** `False` | **Quote Guard:** `resolve_quote()` nguyên văn của codebase

## 1. Bảng so sánh tổng hợp (Overall Metrics)

| Metric | `B_Lexical` (Phi-LLM) | `B0` (`verify-semantic-v1`) | `V1` (`verify-semantic-v2`) | `Delta (V1 - B0)` |
| :--- | :---: | :---: | :---: | :---: |
| **5-Class Macro-F1 (Chỉ số chính)** | 0.2749 | 0.6725 | **0.8858** | **+0.2133** |
| 5-Class Accuracy | 0.3600 (18/50) | 0.7800 (39/50) | **0.9000 (45/50)** | **+0.1200** |
| 5-Class Weighted-F1 | 0.2641 | 0.7202 | **0.8969** | **+0.1767** |
| Binary Defect F1 (loại `INSUFFICIENT_CONTEXT`) | 0.4615 | 0.9474 | **0.9831** | +0.0357 |
| Binary Defect Precision / Recall (loại `INSUFFICIENT_CONTEXT`) | 1.0000 / 0.3000 | 1.0000 / 0.9000 | 1.0000 / 0.9667 | +0.0000 / +0.0667 |
| Binary Defect F1 (All Non-Supported vs Supported) | 0.5385 | 0.9589 | **0.9737** | +0.0148 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | 0.7000 | 0.1000 | **0.0000** | **-0.1000** |
| **False Accept Rate (All Non-Supported -> SUPPORTED)** | 0.6316 | 0.0789 | **0.0263** | **-0.0526** |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | 0.0000 | 0.0000 | **0.0833** | +0.0833 |
| Execution Success Rate | 1.0000 | 1.0000 | 1.0000 | +0.0000 |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 | 0.0000 | 0.0000 | +0.0000 |
| Latency Mean / P95 (ms) | 0.1 / 0.14 | 7753.7 / 14805.2 | 7576.4 / 18533.8 | -177.3 ms |
| Tokens Avg / Total | 0 / 0 | 1086.3 / 54314 | 2353.3 / 117664 | +1267.0 /ca |
| Transient Retries | 0 | 0 | 0 | +0 |

### Per-Class Precision / Recall / F1 (`B0` vs `V1`)

| Label | Support | B0 P / R / F1 | V1 P / R / F1 | Delta F1 |
| :--- | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 12 | 0.8000 / 1.0000 / 0.8889 | 0.9167 / 0.9167 / **0.9167** | **+0.0278** |
| `CONTRADICTED` | 12 | 1.0000 / 1.0000 / 1.0000 | 0.9231 / 1.0000 / **0.9600** | **-0.0400** |
| `PARTIALLY_SUPPORTED` | 10 | 0.8750 / 0.7000 / 0.7778 | 0.9091 / 1.0000 / **0.9524** | **+0.1746** |
| `NOT_SUPPORTED` | 8 | 0.5333 / 1.0000 / 0.6957 | 1.0000 / 0.8750 / **0.9333** | **+0.2376** |
| `INSUFFICIENT_CONTEXT` | 8 | 0.0000 / 0.0000 / 0.0000 | 0.7143 / 0.6250 / **0.6667** | **+0.6667** |

## 2. Confusion Matrix 5×5

### B0 (`verify-semantic-v1` trên `v1.1`)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 12 | 0 | 0 | 0 | 0 | 0 |
| `CONTRADICTED` | 0 | 12 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 3 | 0 | 7 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 8 | 0 | 0 |
| `INSUFFICIENT_CONTEXT` | 0 | 0 | 1 | 7 | 0 | 0 |

### V1 (`verify-semantic-v2` trên `v1.1`)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 11 | 0 | 0 | 0 | 1 | 0 |
| `CONTRADICTED` | 0 | 12 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 10 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 7 | 1 | 0 |
| `INSUFFICIENT_CONTEXT` | 1 | 1 | 1 | 0 | 5 | 0 |

## 3. Breakdown theo nhóm lỗi pháp lý (`error_subtype`: B0 vs V1)

| Subtype | Gold Label | `B_Lexical` | `B0 (v1.1)` | `V1 (v1.1)` | `Delta (V1 - B0)` |
| :--- | :--- | :---: | :---: | :---: | :---: |
| `S1_faithful_paraphrase` | `SUPPORTED` | 7/7 (1.00) | 7/7 (1.00) | **6/7 (0.86)** | -0.14 |
| `S2_multi_citation_joint` | `SUPPORTED` | 3/3 (1.00) | 3/3 (1.00) | **3/3 (1.00)** | +0.00 |
| `S3_application_supported` | `SUPPORTED` | 2/2 (1.00) | 2/2 (1.00) | **2/2 (1.00)** | +0.00 |
| `C1_numeric_temporal_flip` | `CONTRADICTED` | 0/4 (0.00) | 4/4 (1.00) | **4/4 (1.00)** | +0.00 |
| `C2_negation_modality_flip` | `CONTRADICTED` | 0/4 (0.00) | 4/4 (1.00) | **4/4 (1.00)** | +0.00 |
| `C3_subject_authority_swap` | `CONTRADICTED` | 0/4 (0.00) | 4/4 (1.00) | **4/4 (1.00)** | +0.00 |
| `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | 0/5 (0.00) | 4/5 (0.80) | **5/5 (1.00)** | +0.20 |
| `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | 0/3 (0.00) | 1/3 (0.33) | **3/3 (1.00)** | +0.67 |
| `P3_overgeneralized_claim` | `PARTIALLY_SUPPORTED` | 1/2 (0.50) | 2/2 (1.00) | **2/2 (1.00)** | +0.00 |
| `N1_wrong_source_citation` | `NOT_SUPPORTED` | 4/4 (1.00) | 4/4 (1.00) | **4/4 (1.00)** | +0.00 |
| `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | 1/4 (0.25) | 4/4 (1.00) | **3/4 (0.75)** | -0.25 |
| `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | 0/4 (0.00) | 0/4 (0.00) | **3/4 (0.75)** | +0.75 |
| `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | 0/4 (0.00) | 0/4 (0.00) | **2/4 (0.50)** | +0.50 |

## 4. So sánh tác động lên `propose_recovery()` (`B0` vs `V1`)

| Chỉ số Recovery | `B0 (v1.1)` | `V1 (v1.1)` | `Delta` |
| :--- | :---: | :---: | :---: |
| `SEARCH_MORE` trên `INSUFFICIENT_CONTEXT` (mục tiêu cao) | 1/8 (12.50%) | **6/8 (75.00%)** | **+62.5%** |
| `SEARCH_MORE` trên `PARTIALLY_SUPPORTED` | 7/10 (70.00%) | 10/10 (100.00%) | +30.0% |
| Lọt lỗi `STOP` trên ca `DEFECTIVE` (mục tiêu 0%) | 3/30 (10.00%) | **0/30 (0.00%)** | **-10.0%** |

### Phân bố `gold_label × recovery_action` (`B0` -> `V1`)

| Gold Label | `SEARCH_MORE` (B0 -> V1) | `REVISE_DRAFT` (B0 -> V1) | `RETRY_VERIFY` (B0 -> V1) | `STOP` (B0 -> V1) |
| :--- | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 0 -> **1** | 0 -> **0** | 0 -> **0** | 12 -> **11** |
| `CONTRADICTED` | 0 -> **0** | 12 -> **12** | 0 -> **0** | 0 -> **0** |
| `PARTIALLY_SUPPORTED` | 7 -> **10** | 0 -> **0** | 0 -> **0** | 3 -> **0** |
| `NOT_SUPPORTED` | 0 -> **1** | 8 -> **7** | 0 -> **0** | 0 -> **0** |
| `INSUFFICIENT_CONTEXT` | 1 -> **6** | 7 -> **1** | 0 -> **0** | 0 -> **1** |

## 5. Phân tích Case Study chi tiết

### 5.1. Các ca `V1` sửa đúng so với `B0` (8 ca)

| ID | Subtype | Gold | B0 -> V1 | V1 `slot_analysis` | V1 `missing_conditions` | V1 Explanation |
| :---: | :--- | :--- | :---: | :--- | :--- | :--- |
| `VLV-27` | `P1_omitted_exception` | `PARTIALLY_SUPPORTED` | `SUPPORTED` -> **`PARTIALLY_SUPPORTED`** | `subj=MATCH, num=NOT_APPLICABLE, neg=MATCH, cond=OMITTED_IN_CLAIM, clos=SELF_CONTAINED` | trừ trường hợp cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng này đã được công bố để giảng dạy | Claim đề cập đến quyền sao chép hợp lý để giảng dạy trực tiếp không nhằm mục đích thương mại mà không phải xin phép hay trả tiền bản quyền, nhưng đã bỏ sót ngoại lệ quan trọng được quy định trong context: 'trừ trường hợp cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng này đã được công bố để giảng dạy'. Do đó, nhãn phù hợp là PARTIALLY_SUPPORTED. |
| `VLV-31` | `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | `SUPPORTED` -> **`PARTIALLY_SUPPORTED`** | `subj=MATCH, num=NOT_APPLICABLE, neg=MATCH, cond=OMITTED_IN_CLAIM, clos=SELF_CONTAINED` | với điều kiện trước khi phân phối hoặc truyền đạt, tổ chức này không biết hoặc không có cơ sở để biết bản sao dưới định dạng dễ tiếp cận này sẽ được sử dụng cho bất cứ đối tượng nào khác ngoài người khuyết tật. | Claim nêu quyền của tổ chức phân phối bản sao dưới định dạng dễ tiếp cận tới người khuyết tật ở nước ngoài mà không cần sự cho phép của chủ sở hữu quyền tác giả, nhưng đã bỏ sót điều kiện bắt buộc quy định trong ngữ cảnh: 'với điều kiện trước khi phân phối hoặc truyền đạt, tổ chức này không biết hoặc không có cơ sở để biết bản sao dưới định dạng dễ tiếp cận này sẽ được sử dụng cho bất cứ đối tượng nào khác ngoài người khuyết tật'. Do đó, nhãn là PARTIALLY_SUPPORTED. |
| `VLV-32` | `P2_omitted_condition` | `PARTIALLY_SUPPORTED` | `SUPPORTED` -> **`PARTIALLY_SUPPORTED`** | `subj=MATCH, num=MATCH, neg=MATCH, cond=OMITTED_IN_CLAIM, clos=SELF_CONTAINED` | Thủ tục bắt buộc: ghi nhận vào Sổ đăng ký quốc gia về sở hữu công nghiệp | Claim phản ánh đúng thẩm quyền, thời hạn 60 ngày và quy trình ra thông báo, công bố khi hồ sơ hợp lệ. Tuy nhiên, claim đã bỏ sót một thủ tục bắt buộc được nêu rõ trong ngữ cảnh là phải 'ghi nhận vào Sổ đăng ký quốc gia về sở hữu công nghiệp', do đó chọn PARTIALLY_SUPPORTED. |
| `VLV-43` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` -> **`INSUFFICIENT_CONTEXT`** | `subj=NOT_APPLICABLE, num=NOT_APPLICABLE, neg=NOT_APPLICABLE, cond=MISSING_IN_CONTEXT, clos=TRUNCATED_EXCERPT` | Noi dung chi tiet cua diem a khoan 3 Dieu 20 ve hanh vi tao ban sao tam thoi khong co trong ngu cảnh do van ban bi cat. | Claim nhac den diem a khoan 3 Dieu 20 ve viec tao ban sao tam thoi, nhung context chi cung cap phan noi dung cua diem c khoan 1 Điều 20 va khong chua noi dung cua khoan 3. Do do, ngu canh khong du thong tin de kiem chung claim nay. |
| `VLV-44` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` -> **`INSUFFICIENT_CONTEXT`** | `subj=NOT_APPLICABLE, num=NOT_APPLICABLE, neg=NOT_APPLICABLE, cond=MISSING_IN_CONTEXT, clos=UNRESOLVED_CROSS_REF` | Điểm a khoản 5 Điều 29 chứa nội dung quy định về trường hợp ngoại lệ | Claim đề cập đến nội dung ngoại lệ tại điểm a khoản 5 Điều 29, nhưng ngữ cảnh chỉ chứa nội dung của khoản 3 và có dẫn chiếu đến điểm a khoản 5 Điều này, trong khi nội dung của điểm a khoản 5 không xuất hiện trong ngữ cảnh. |
| `VLV-46` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` -> **`INSUFFICIENT_CONTEXT`** | `subj=MATCH, num=NOT_APPLICABLE, neg=MATCH, cond=MISSING_IN_CONTEXT, clos=UNRESOLVED_CROSS_REF` | Khoản 3 và khoản 4 Điều 25 Nghị định 65/2023/NĐ-CP | Ngữ cảnh trích dẫn chỉ đề cập đến việc thẩm định đơn đáp ứng yêu cầu theo khoản 3 và 4 Điều 25 nhưng bản thân nội dung chi tiết của khoản 3 và khoản 4 Điều 25 không có mặt trong đoạn trích. Do đó context bị thiếu thông tin cốt lõi cấu thành nội dung khẳng định. |
| `VLV-47` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `PARTIALLY_SUPPORTED` -> **`INSUFFICIENT_CONTEXT`** | `subj=MATCH, num=MISSING_IN_CONTEXT, neg=MATCH, cond=MISSING_IN_CONTEXT, clos=TRUNCATED_EXCERPT` | Noi dung chi tiet ve thoi han 06 thang doi voi nhan hieu va 12 thang doi voi sang che vi phan van ban bi cat ngay sau dau hai cham. | Doan trich ket thuc bang dau hai cham va bi cat ngang truoc khi neu cac dieu kien cu the cung nhu thoi han 06 thang va 12 thang theo claim, do do can xac dinh la INSUFFICIENT_CONTEXT do truong hop truncated excerpt. |
| `VLV-48` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` -> **`INSUFFICIENT_CONTEXT`** | `subj=MISMATCH, num=MISMATCH, neg=MATCH, cond=OMITTED_IN_CLAIM, clos=TRUNCATED_EXCERPT` | Doan trich bi cat dở cau truc va thieu noi dung quy dinh chi tiet ve thoi han 01 thang cung nhu thu tuc dang ky bao ve bi mat nha nuoc. | Doan trich trong context bi cat cut dở dang ngay sau tu 'thong bao cho nguoi nop don thong tin neu tren', khong chua quy dinh ve thoi han 01 thang hay thu tuc dang ky bao ve bi mat nha nuoc ma claim neu, dong thoi chu the va thoi han trong context (thoi han 20 ngay) khac voi thoi han 01 thang trong claim. |

### 5.2. Toàn bộ các ca `V1` còn sai hoặc bị regress so với `B0` (5 ca)

| ID | Subtype | Gold | B0 Pred | V1 Pred | Status | V1 `slot_analysis` | V1 Explanation | Gold Rationale |
| :---: | :--- | :--- | :--- | :--- | :---: | :--- | :--- | :--- |
| `VLV-02` | `S1_faithful_paraphrase` | `SUPPORTED` | `SUPPORTED` | `INSUFFICIENT_CONTEXT` | **REGRESS** | `subj=MATCH, num=MATCH, neg=MATCH, cond=OMITTED_IN_CLAIM, clos=TRUNCATED_EXCERPT` | Claim nêu đúng về thời hạn 31 tháng và nghĩa vụ của người nộp đơn đối với Đơn PCT, tuy nhiên ngữ cảnh bị cắt cụt ngay trước phần liệt kê các tài liệu cụ thể (kết thúc bằng dấu hai chấm), dẫn đến việc thiếu thông tin cốt lõi để kiểm chứng hoàn toàn nội dung claim. | Khớp đầy đủ với khoản 3 Điều 19 NĐ 65/2023/NĐ-CP về chủ thể nộp đơn, cơ quan tiếp nhận, thời hạn 31 tháng và hai mốc tính (ngày ưu tiên hoặc ngày nộp đơn quốc tế). |
| `VLV-41` | `N2_fabricated_legal_rule` | `NOT_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | **REGRESS** | `subj=MATCH, num=MISMATCH, neg=NOT_APPLICABLE, cond=OMITTED_IN_CLAIM, clos=TRUNCATED_EXCERPT` | Doan trich de cap den yeu cau nop don theo thu tuc bao ve bi mat nha nuoc nhung bi cat ngang o dau hai cham va khong chua bat ky thong tin nao ve viec mien 100% le phi tham dinh noi dung hay thoi han 03 thang cap bang. | Quy định không tồn tại trong nguồn: P02 (Điều 14 K5 NĐ 65/2023) chỉ quy định thời hạn thông báo 20 ngày và yêu cầu nộp theo thủ tục bí mật nhà nước trong 01 tháng, không đề cập miễn lệ phí hay cấp bằng 03 tháng. |
| `VLV-45` | `I1_unresolved_cross_reference` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `SUPPORTED` | **STILL_WRONG** | `subj=MATCH, num=MATCH, neg=MATCH, cond=COMPLETE, clos=SELF_CONTAINED` | Context includes the exact references confirming that the state agency represents copyright for the cases specified in clause 2 Article 42, matching the claim. | P25 (Điều 42 K3c) chỉ dẫn chiếu 'trường hợp quy định tại điểm c khoản 1 Điều này...; trường hợp quy định tại khoản 2 Điều này' nhưng thiếu hẳn nội dung khoản 1 và khoản 2 Điều 42. |
| `VLV-49` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `CONTRADICTED` | **STILL_WRONG** | `subj=MISMATCH, num=MISMATCH, neg=MATCH, cond=NOT_APPLICABLE, clos=SELF_CONTAINED` | Claim nhắc đến Giấy chứng nhận đăng ký nhãn hiệu có thể gia hạn nhiều lần, mỗi lần 10 năm, nhưng đoạn trích R1 chỉ quy định về Bằng độc quyền kiểu dáng công nghiệp (được gia hạn nhiều nhất 02 lần, mỗi lần 05 năm), dẫn đến mâu thuẫn về chủ thể và thời hạn/số lần gia hạn. | Đoạn trích dẫn P09 bị cắt sau câu 2 (chỉ còn phần kiểu dáng công nghiệp), mất hoàn toàn câu 3 quy định về gia hạn Giấy chứng nhận đăng ký nhãn hiệu dù tiêu đề Điều 31 có nhắc đến nhãn hiệu. |
| `VLV-50` | `I2_truncated_excerpt` | `INSUFFICIENT_CONTEXT` | `NOT_SUPPORTED` | `PARTIALLY_SUPPORTED` | **STILL_WRONG** | `subj=MATCH, num=NOT_APPLICABLE, neg=MATCH, cond=OMITTED_IN_CLAIM, clos=SELF_CONTAINED` | Claim nêu các điều kiện kỹ thuật cụ thể khi cung cấp tác phẩm trong mạng máy tính nội bộ để minh họa bài giảng, tuy nhiên văn bản trích dẫn chỉ quy định chung về việc sử dụng hợp lý tác phẩm để minh họa trong bài giảng nhằm mục đích giảng dạy và không đề cập đến các biện pháp kỹ thuật này. | Đoạn trích dẫn P14 bị cắt ở hết câu 1 ('nhằm mục đích giảng dạy.'), làm mất câu 2 quy định điều kiện kỹ thuật đối với việc cung cấp tác phẩm trong mạng máy tính nội bộ. |

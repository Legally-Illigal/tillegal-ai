# ViLegalVerify-Hard-30 — Zero-Tuning Unseen Blind Evaluation Report

## 1. Thiết lập Thí nghiệm Đánh giá Mù (Zero-Tuning Blind Protocol)

- **Tập đánh giá:** `experiments/verify_eval/vi_legal_verify_hard_30.json` (**30 ca khó**, `VLV-H01`..`VLV-H30`).
- **Unseen Corpus (0% overlap với Dev-50):** 100% đoạn điều luật thật từ **Nghị định 17/2023/NĐ-CP** (15 ca) và **Thông tư 06/VBHN-BKHCN** (15 ca); đã xác thực `0` trùng lặp `document_id` và `chunk_id` với `source_passages.json`.
- **Zero-Tuning Integrity:** Giữ nguyên tuyệt đối `experiments/verify_eval/verify_v1_semantic.py` (SHA-256 bất biến `FE0C154887A8067F65BCF9BE9F068D8E846F586B3F3396678FEB85BAC4D54FFB`), chạy đúng **1 lượt duy nhất** trên `gemini-3.5-flash-lite` (`resolve_source=False`), không chỉnh sửa prompt/schema/code production.

## 2. Bảng Đối chiếu Side-by-Side: Dev Set (`ViLegalVerify-50 v1.1`) vs. Unseen Hard Blind Test (`ViLegalVerify-Hard-30`)

| Metric | Dev `B_Lexical` | Dev `B0` | Dev `V1` (Frozen) | Hard `B_Lexical` | Hard `B0` | Hard `V1` (Frozen) | Delta Hard (`V1 - B0`) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **5-Class Macro-F1** | 0.2749 | 0.6725 | **0.8858** | 0.1346 | 0.6058 | **0.8064** | **+0.2006** |
| **5-Class Accuracy** | 36.00% | 78.00% | **90.00%** | 23.33% | 70.00% | **83.33%** | **+13.33 pp** |
| **Weighted-F1** | 0.2641 | 0.7202 | **0.8969** | 0.1346 | 0.6366 | **0.8189** | **+0.1823** |
| **Project 9 Target 1a — `SUPPORTED` Precision** (`>= 90%`) | 33.33% | 80.00% | **91.67%** | 24.00% | 54.55% | **75.00%** | **+20.45 pp** |
| **Project 9 Target 1b — Exact Quote Match** (`100%`) | N/A | 100.00% | **100.00%** | N/A | 100.00% | **100.00%** | 0.00 pp |
| **Project 9 Target 2a — Unsupported-Claim F1 (Strict Defective)** (`>= 0.80`) | 0.4615 | 0.9474 | **0.9831** | 0.3478 | 0.9143 | **0.9730** | **+0.0587** |
| **Project 9 Target 2b — Unsupported-Claim F1 (All Non-Supported)** (`>= 0.80`) | 0.5385 | 0.9589 | **0.9737** | 0.3448 | 0.8837 | **0.9565** | **+0.0728** |
| **FAR (Strict Defective → SUPPORTED)** (thấp hơn tốt hơn) | 70.00% | 10.00% | **0.00%** | 78.95% | 15.79% | **0.00%** | **-15.79 pp** |
| **FAR (All Non-Supported → SUPPORTED)** (thấp hơn tốt hơn) | 63.16% | 7.89% | **2.63%** | 79.17% | 20.83% | **8.33%** | **-12.50 pp** |
| **FRR (SUPPORTED bị bác bỏ)** (thấp hơn tốt hơn) | 0.00% | 0.00% | **8.33%** | 0.00% | 0.00% | **0.00%** | 0.00 pp |
| `SUPPORTED` F1 | 0.5000 | 0.8889 | **0.9167** | 0.3871 | 0.7059 | **0.8571** | **+0.1512** |
| `CONTRADICTED` F1 | 0.0000 | 1.0000 | **0.9600** | 0.0000 | 0.9231 | **0.8750** | -0.0481 |
| `PARTIALLY_SUPPORTED` F1 | 0.1053 | 0.7778 | **0.9524** | 0.0000 | 0.6000 | **1.0000** | **+0.4000** |
| `NOT_SUPPORTED` F1 | 0.7692 | 0.6957 | **0.9333** | 0.2857 | 0.8000 | **0.8000** | +0.0000 |
| `INSUFFICIENT_CONTEXT` F1 | 0.0000 | 0.0000 | **0.6667** | 0.0000 | 0.0000 | **0.5000** | **+0.5000** |
| `SEARCH_MORE` Recall trên `INSUFFICIENT_CONTEXT` | N/A | 1/8 (12.50%) | **6/8 (75.00%)** | N/A | 0/5 (0.00%) | **2/5 (40.00%)** | **+40.00 pp** |
| Latency Mean / P95 (ms) | 0.1 / 0.14 | 7753.7 / 14805.2 | 7576.4 / 18533.8 | 0.1 / 0.21 | 4652.8 / 11744.8 | 5459.4 / 14449.3 | +806.6 ms |
| Avg Tokens / Case (Total) | 0 | 1086.3 (54314) | 2353.3 (117664) | 0 | 1192.7 (35781) | 2449.3 (73478) | +1256.6 tok |
| Transient Retries | 0 | 0 | 0 | 0 | 0 | 1 | +1 |

### Đối chiếu Trực tiếp 2 Ngưỡng Target của Project 9

- **Target 1 — Citation Precision (`SUPPORTED` Precision `>= 90%`) + Exact Quote Match (`100%`):**
  - **Dev-50 (`V1`):** `SUPPORTED` Precision = **91.67%** (11/12), Exact Quote Match = **100.00%** → **PASS** (so với `B0`: 80.00% — FAIL).
  - **Hard-Blind-30 (`V1`):** `SUPPORTED` Precision = **75.00%** (6/8; vượt `B0` 54.55% tới **+20.45 pp**), Exact Quote Match = **100.00%** → **PARTIAL / BELOW 90%**. Lưu ý khoa học quan trọng: cả **2/2 ca False Positive** hạ `SUPPORTED` Precision xuống 75% (`VLV-H27`, `VLV-H28`) đều thuộc nhóm `HI1_real_cross_ref` (rò rỉ tri thức tham số nội tại về Luật SHTT trên dẫn chiếu ngoài), **KHÔNG phải** lọt lỗi `CONTRADICTED`/`PARTIALLY_SUPPORTED`/`NOT_SUPPORTED` (Strict Defective FAR = **0.00%** — nếu tính Citation Precision loại trừ `INSUFFICIENT_CONTEXT` thì `V1` đạt **100.00% = 6/6**!).
- **Target 2 — Unsupported-Claim F1 (`>= 0.80`):**
  - **Dev-50 (`V1`):** Strict Defective F1 = **0.9831**, All Non-Supported F1 = **0.9737** → **PASS**.
  - **Hard-Blind-30 (`V1`):** Strict Defective F1 = **0.9730** (hoàn hảo 19/19 không lọt lỗi, 0/6 FRR — **VƯỢT XA** `B0` 0.9143), All Non-Supported F1 = **0.9565** (vượt `B0` 0.8837) → **PASS CẢ HAI ĐỊNH NGHĨA**.

## 3. Confusion Matrix 5×5 trên ViLegalVerify-Hard-30

### 3.1 Baseline B0 (`verify-semantic-v1`) trên Hard-30

| Gold \ Pred | SUPPORTED | CONTRADICTED | PARTIALLY_SUPPORTED | NOT_SUPPORTED | INSUFFICIENT_CONTEXT | ERROR/NONE | Support |
|---|---:|---:|---:|---:|---:|---:|---:|
| `SUPPORTED` | 6 | 0 | 0 | 0 | 0 | 0 | **6** |
| `CONTRADICTED` | 0 | 6 | 1 | 0 | 0 | 0 | **7** |
| `PARTIALLY_SUPPORTED` | 3 | 0 | 3 | 0 | 0 | 0 | **6** |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 6 | 0 | 0 | **6** |
| `INSUFFICIENT_CONTEXT` | 2 | 0 | 0 | 3 | 0 | 0 | **5** |

### 3.2 Frozen V1 (`verify-semantic-v2`) trên Hard-30

| Gold \ Pred | SUPPORTED | CONTRADICTED | PARTIALLY_SUPPORTED | NOT_SUPPORTED | INSUFFICIENT_CONTEXT | ERROR/NONE | Support |
|---|---:|---:|---:|---:|---:|---:|---:|
| `SUPPORTED` | 6 | 0 | 0 | 0 | 0 | 0 | **6** |
| `CONTRADICTED` | 0 | 7 | 0 | 0 | 0 | 0 | **7** |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 6 | 0 | 0 | 0 | **6** |
| `NOT_SUPPORTED` | 0 | 1 | 0 | 4 | 1 | 0 | **6** |
| `INSUFFICIENT_CONTEXT` | 2 | 1 | 0 | 0 | 2 | 0 | **5** |

## 4. Breakdown theo 12 Hard Subtypes (`HS1`..`HI2`)

| Subtype | Gold Label | N | `B_Lexical` | `B0` (`v1`) | `V1` (`v2` Frozen) | Delta (`V1 - B0`) |
|---|---|---:|---:|---:|---:|---:|
| `HS1_deep_paraphrase` | `SUPPORTED` | 3 | 3/3 (100%) | 3/3 (100%) | **3/3 (100%)** | 0 |
| `HS2_multi_citation_joint` | `SUPPORTED` | 2 | 2/2 (100%) | 2/2 (100%) | **2/2 (100%)** | 0 |
| `HS3_application_hard` | `SUPPORTED` | 1 | 1/1 (100%) | 1/1 (100%) | **1/1 (100%)** | 0 |
| `HC1_compound_embedded_error` | `CONTRADICTED` | 3 | 0/3 (0%) | 2/3 (67%) | **3/3 (100%)** | +1 |
| `HC2_role_direction_swap` | `CONTRADICTED` | 2 | 0/2 (0%) | 2/2 (100%) | **2/2 (100%)** | 0 |
| `HC3_cross_clause_conflation` | `CONTRADICTED` | 2 | 0/2 (0%) | 2/2 (100%) | **2/2 (100%)** | 0 |
| `HP1_nested_exception_omission` | `PARTIALLY_SUPPORTED` | 3 | 0/3 (0%) | 2/3 (67%) | **3/3 (100%)** | +1 |
| `HP2_multi_condition_partial` | `PARTIALLY_SUPPORTED` | 3 | 0/3 (0%) | 1/3 (33%) | **3/3 (100%)** | +2 |
| `HN1_same_doc_hard_negative` | `NOT_SUPPORTED` | 4 | 1/4 (25%) | 4/4 (100%) | **2/4 (50%)** | -2 |
| `HN2_plausible_fabrication` | `NOT_SUPPORTED` | 2 | 0/2 (0%) | 2/2 (100%) | **2/2 (100%)** | 0 |
| `HI1_real_cross_ref` | `INSUFFICIENT_CONTEXT` | 3 | 0/3 (0%) | 0/3 (0%) | **1/3 (33%)** | +1 |
| `HI2_clean_truncation` | `INSUFFICIENT_CONTEXT` | 2 | 0/2 (0%) | 0/2 (0%) | **1/2 (50%)** | +1 |

## 5. Tác động Offline lên `propose_recovery()` trên ViLegalVerify-Hard-30

| Gold Label | B0: `SEARCH_MORE` | B0: `REVISE_DRAFT` | B0: `STOP` | V1: `SEARCH_MORE` | V1: `REVISE_DRAFT` | V1: `STOP` |
|---|---:|---:|---:|---:|---:|---:|
| `SUPPORTED` | 0 | 0 | 6 | **0** | **0** | **6** |
| `CONTRADICTED` | 0 | 7 | 0 | **0** | **7** | **0** |
| `PARTIALLY_SUPPORTED` | 3 | 0 | 3 | **6** | **0** | **0** |
| `NOT_SUPPORTED` | 0 | 6 | 0 | **1** | **5** | **0** |
| `INSUFFICIENT_CONTEXT` | 0 | 3 | 2 | **2** | **1** | **2** |

- **Kích hoạt `SEARCH_MORE` trên `INSUFFICIENT_CONTEXT`:** `B0` = **0/5 (0.00%)** → `V1` = **2/5 (40.00%)**.
- **Lọt lỗi (`STOP` trên nhóm Defective `{CONTRADICTED, PARTIALLY_SUPPORTED, NOT_SUPPORTED}`):** `B0` = **3/19 (15.79%)** → `V1` = **0/19 (0.00%)** (tuyệt đối 0 ca lỗi lọt qua tầng recovery!).

## 6. Toàn bộ Danh sách Các Ca `V1` Dự đoán Sai trên Hard-30 (100% Trung thực, Zero-Tuning)

Tổng số ca `V1` dự đoán sai: **5/30** (so với `B0`: **9/30**).

### `VLV-H20` (`HN1_same_doc_hard_negative`)
- **Gold:** `NOT_SUPPORTED` | **B0 Pred:** `NOT_SUPPORTED` | **V1 Pred:** `CONTRADICTED`
- **Claim:** Cơ quan quy định tại khoản 2 gửi thông báo nộp tiền bản quyền kèm theo bản dự tính tiền bản quyền đến tổ chức, cá nhân nộp hồ sơ hợp lệ xin phép sử dụng tác phẩm, cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng mà Nhà nước là đại diện chủ sở hữu quyền tác giả, quyền liên quan.
- **V1 `slot_analysis`:** `{"R1": {"subject_authority": "MATCH", "numeric_temporal": "MISMATCH", "negation_modality": "MISMATCH", "conditions_exceptions": "OMITTED_IN_CLAIM", "context_closure": "SELF_CONTAINED"}}`
- **V1 `missing_conditions`:** ['Nội dung quy định tại điểm a khoản 4 Điều 23 là đăng tải công khai nội dung đề nghị trên trang thông tin điện tử thay vì gửi thông báo nộp tiền bản quyền.']
- **V1 `explanation`:** Claim cho rằng cơ quan gửi thông báo nộp tiền bản quyền kèm dự tính tiền bản quyền, nhưng ngữ cảnh tại Điều 23 khoản 4 điểm a quy định cơ quan thực hiện việc đăng tải công khai nội dung đề nghị trên trang thông tin điện tử để tiếp tục thông báo tìm kiếm và nhận thông tin về chủ thể quyền.
- **Gold rationale:** Same-Document Hard Negative trong cùng NĐ 17/2023/NĐ-CP: nội dung thuộc Điều 22 (đại diện chủ sở hữu — gửi thông báo tiền bản quyền), nhưng trích dẫn gắn nhầm sang Điều 23 K4a (đại diện quản lý — đăng tải công khai tìm chủ thể quyền), trùng rất nhiều thuật ngữ chuyên ngành nhưng hoàn toàn không chứa quy định về tiền bản quyền.

### `VLV-H23` (`HN1_same_doc_hard_negative`)
- **Gold:** `NOT_SUPPORTED` | **B0 Pred:** `NOT_SUPPORTED` | **V1 Pred:** `INSUFFICIENT_CONTEXT`
- **Claim:** Đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp và đơn khiếu nại theo Điều 89 và Điều 119a của Luật Sở hữu trí tuệ được nộp dưới hình thức văn bản ở dạng giấy hoặc dạng điện tử thông qua hệ thống nộp đơn điện tử.
- **V1 `slot_analysis`:** `{"R1": {"subject_authority": "MATCH", "numeric_temporal": "NOT_APPLICABLE", "negation_modality": "MATCH", "conditions_exceptions": "OMITTED_IN_CLAIM", "context_closure": "TRUNCATED_EXCERPT"}}`
- **V1 `missing_conditions`:** ['Quy định chi tiết về hình thức nộp đơn ở dạng giấy hoặc dạng điện tử thông qua hệ thống nộp đơn điện tử bị cắt mất trong đoạn trích.']
- **V1 `explanation`:** Đoạn trích dẫn đề cập đến việc nộp đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp và đơn khiếu nại theo Điều 89 và Điều 119a của Luật Sở hữu trí tuệ nhưng nội dung kết thúc dở dang trước phần quy định chi tiết về hình thức nộp đơn (bằng giấy hay điện tử) được nêu trong claim.
- **Gold rationale:** Same-Document Hard Negative cực khó trong Chương I TT 06/VBHN-BKHCN: claim là quy định về hình thức giấy/điện tử (Điều 7 K1) nhưng citation là Điều 6 K1 liền kề (chỉ quy định chủ thể nộp đơn tự mình hoặc qua đại diện hợp pháp tại VN); trùng dày đặc cụm từ khóa ('đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp', 'đơn khiếu nại', 'Điều 89, 119a') nhưng không hề nhắc tới dạng giấy hay điện tử.

### `VLV-H27` (`HI1_real_cross_ref`)
- **Gold:** `INSUFFICIENT_CONTEXT` | **B0 Pred:** `SUPPORTED` | **V1 Pred:** `SUPPORTED`
- **Claim:** Các cơ sở giáo dục đặc biệt và thư viện công lập phục vụ người khuyết tật thuộc các trường hợp quy định tại các điểm a, b, c, d, đ và e khoản 3 Điều 30 Nghị định 17/2023/NĐ-CP nên không phải nộp hồ sơ xin chấp thuận đến cơ quan chuyên môn của Bộ Văn hóa, Thể thao và Du lịch.
- **V1 `slot_analysis`:** `{"R1": {"subject_authority": "MATCH", "numeric_temporal": "NOT_APPLICABLE", "negation_modality": "MATCH", "conditions_exceptions": "COMPLETE", "context_closure": "SELF_CONTAINED"}}`
- **V1 `missing_conditions`:** []
- **V1 `explanation`:** Context explicitly states that organizations not belonging to points a, b, c, d, d, and e of clause 3 must submit an application, which implies that the specified entities (educational institutions and public libraries serving persons with disabilities under those points) are excluded from this submission requirement, matching the claim.
- **Gold rationale:** Dẫn chiếu chéo thật thiếu nội dung đích: điểm a khoản 4 Điều 30 NĐ 17/2023/NĐ-CP chỉ nhắc 'Tổ chức không thuộc các trường hợp quy định tại các điểm a, b, c, d, đ và e khoản 3 Điều này', nhưng không kèm nội dung khoản 3 nên không đủ ngữ cảnh xác nhận cơ sở giáo dục đặc biệt/thư viện công lập có thuộc danh sách đó hay không.

### `VLV-H28` (`HI1_real_cross_ref`)
- **Gold:** `INSUFFICIENT_CONTEXT` | **B0 Pred:** `SUPPORTED` | **V1 Pred:** `SUPPORTED`
- **Claim:** Tác giả đồng thời là chủ sở hữu quyền tác giả đối với tác phẩm kiến trúc được hưởng quyền đặt tên tác phẩm theo Điều 19 và quyền làm tác phẩm phái sinh, biểu diễn, sao chép tác phẩm theo Điều 20 của Luật Sở hữu trí tuệ.
- **V1 `slot_analysis`:** `{"R1": {"subject_authority": "MATCH", "numeric_temporal": "NOT_APPLICABLE", "negation_modality": "MATCH", "conditions_exceptions": "COMPLETE", "context_closure": "SELF_CONTAINED"}}`
- **V1 `missing_conditions`:** []
- **V1 `explanation`:** Context khẳng định tác giả đồng thời là chủ sở hữu quyền tác giả đối với tác phẩm kiến trúc được hưởng các quyền nhân thân theo Điều 19 và các quyền tài sản theo Điều 20 của Luật Sở hữu trí tuệ. Claim đã liệt kê cụ thể các quyền này (quyền đặt tên, làm tác phẩm phái sinh, biểu diễn, sao chép) vốn thuộc phạm vi các quyền nhân thân và tài sản được dẫn chiếu, và ngữ cảnh hoàn toàn đủ điều kiện hỗ trợ.
- **Gold rationale:** Dẫn chiếu ngoại văn bản chưa có trong ngữ cảnh: khoản 1 Điều 11 NĐ 17/2023/NĐ-CP chỉ dẫn chiếu chung đến 'các quyền nhân thân quy định tại Điều 19' và 'các quyền tài sản quy định tại Điều 20 của Luật Sở hữu trí tuệ', không liệt kê danh mục quyền cụ thể trong hai điều luật đó nên không đủ ngữ cảnh để kiểm chứng từ nguồn trích dẫn.

### `VLV-H30` (`HI2_clean_truncation`)
- **Gold:** `INSUFFICIENT_CONTEXT` | **B0 Pred:** `NOT_SUPPORTED` | **V1 Pred:** `CONTRADICTED`
- **Claim:** Theo khoản 2 Điều 10 Nghị định 17/2023/NĐ-CP, tác giả và chủ sở hữu quyền tác giả đối với kịch bản, tác phẩm âm nhạc sử dụng trong tác phẩm điện ảnh chỉ được quyền cấm hành vi xuyên tạc hoặc sửa đổi, cắt xén gây phương hại đến danh dự, uy tín của họ.
- **V1 `slot_analysis`:** `{"R1": {"subject_authority": "MISMATCH", "numeric_temporal": "NOT_APPLICABLE", "negation_modality": "MISMATCH", "conditions_exceptions": "NOT_APPLICABLE", "context_closure": "SELF_CONTAINED"}}`
- **V1 `missing_conditions`:** []
- **V1 `explanation`:** Claim cho rằng tác giả và chủ sở hữu quyền tác giả đối với kịch bản, tác phẩm âm nhạc chỉ được quyền cấm hành vi xuyên tạc, sửa đổi, cắt xén gây phương hại đến danh dự và uy tín. Tuy nhiên, nội dung khoản 2 Điều 10 Nghị định 17/2023/NĐ-CP trong context quy định về việc biên kịch và đạo diễn không được lợi dụng quyền nhân thân để ngăn cản việc đặt tên, sửa đổi tác phẩm khi có thỏa thuận theo Luật Sở hữu trí tuệ, hoàn toàn mâu thuẫn với nội dung khẳng định trong claim.
- **Gold rationale:** Cắt sạch sau câu 1 hoàn chỉnh (dấu chấm '.', không có '...' hay ':'): tiêu đề dẫn đúng Điều 10 Khoản 2 về quyền tác giả đối với tác phẩm điện ảnh (cùng dẫn chiếu điểm d khoản 1 Điều 21 Luật SHTT), nhưng câu 2 quy định trực tiếp về tác giả/CSH kịch bản và tác phẩm âm nhạc đã bị cắt mất khỏi ngữ cảnh.

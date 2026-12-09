# Báo cáo Đánh giá Verify Agent — V1 Smoke 3

- **Dataset:** `ViLegalVerify-50-v1.1` (3 ca)
- **Model:** `gemini-3.5-flash-lite` | **Prompt:** `verify-semantic-v2` | **`resolve_source`:** `False`
- **Timestamp (UTC):** `2026-12-08T15:28:19.255346+00:00`

## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)

| Metric | Giá trị |
| :--- | :---: |
| **5-Class Macro-F1 (Chính)** | **0.1600** |
| 5-Class Accuracy | 0.6667 (2/3) |
| 5-Class Weighted-F1 | 0.8000 |
| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | 0.0000 / 0.0000 / 0.0000 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **0.0000** (All Non-Supported: 0.0000) |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **0.3333** |
| Execution Success Rate (không lỗi VerifyError) | 1.0000 (3/3) |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 (0/3) |
| Latency Mean / P95 (ms) | 9748.2 ms / 11648.8 ms |
| Tokens Total / Avg per case | 6569 / 2189.7 (prompt=5390, completion=1179) |
| Policy `overall_status` distribution | `{'UNVERIFIED': 2, 'INSUFFICIENT_EVIDENCE': 1}` |
| Error codes distribution | `{}` |

### Per-Class Precision / Recall / F1

| Label | Support | TP | FP | FN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 3 | 2 | 0 | 1 | 1.0000 | 0.6667 | 0.8000 |
| `CONTRADICTED` | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 |
| `INSUFFICIENT_CONTEXT` | 0 | 0 | 1 | 0 | 0.0000 | 0.0000 | 0.0000 |

### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 2 | 0 | 0 | 0 | 1 | 0 |
| `CONTRADICTED` | 0 | 0 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 0 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 0 | 0 | 0 |
| `INSUFFICIENT_CONTEXT` | 0 | 0 | 0 | 0 | 0 | 0 |

## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)

| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |
| :--- | :--- | :---: | :---: | :---: |
| `S1_faithful_paraphrase` | `SUPPORTED` | 2/3 | 0.6667 | 0 |

## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi (1/3 ca)

| ID | Subtype | Gold | Predicted | Errors | Model Explanation | Gold Rationale |
| :---: | :--- | :--- | :--- | :--- | :--- | :--- |
| `VLV-02` | `S1_faithful_paraphrase` | `SUPPORTED` | `INSUFFICIENT_CONTEXT` | `-` | Claim nêu đúng về nghĩa vụ nộp tài liệu trong thời hạn 31 tháng cho cơ quan quản lý nhà nước về quyền sở hữu công nghiệp đối với đơn PCT, tuy nhiên ngữ cảnh bị cắt dở ở cuối câu ngay trước danh mục các tài liệu cụ thể cần nộp. Do đó, ngữ cảnh bị coi là cắt cụt và thiếu phần điều kiện liệt kê tài liệu. | Khớp đầy đủ với khoản 3 Điều 19 NĐ 65/2023/NĐ-CP về chủ thể nộp đơn, cơ quan tiếp nhận, thời hạn 31 tháng và hai mốc tính (ngày ưu tiên hoặc ngày nộp đơn quốc tế). |

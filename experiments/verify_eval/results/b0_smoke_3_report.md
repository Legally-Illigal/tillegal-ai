# Báo cáo Đánh giá Verify Agent — Baseline B0 (gemini-3.5-flash-lite, verify-semantic-v1)

- **Dataset:** `ViLegalVerify-50` (3 ca)
- **Model:** `gemini-3.5-flash-lite` | **Prompt:** `verify-semantic-v1` | **`resolve_source`:** `False`
- **Timestamp (UTC):** `2026-12-08T14:54:47.578853+00:00`

## 1. Kết quả tổng quan (5-Class & Binary Defect Detection)

| Metric | Giá trị |
| :--- | :---: |
| **5-Class Macro-F1 (Chính)** | **0.2000** |
| 5-Class Accuracy | 1.0000 (3/3) |
| 5-Class Weighted-F1 | 1.0000 |
| Binary Defect Precision / Recall / F1 (loại `INSUFFICIENT_CONTEXT`) | 0.0000 / 0.0000 / 0.0000 |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | **0.0000** (All Non-Supported: 0.0000) |
| **False Reject Rate (FRR — SUPPORTED -> Non-Supported)** | **0.0000** |
| Execution Success Rate (không lỗi VerifyError) | 1.0000 (3/3) |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 (0/3) |
| Latency Mean / P95 (ms) | 4677.0 ms / 8096.1 ms |
| Tokens Total / Avg per case | 0 / 0.0 (prompt=0, completion=0) |
| Policy `overall_status` distribution | `{'UNVERIFIED': 3}` |
| Error codes distribution | `{}` |

### Per-Class Precision / Recall / F1

| Label | Support | TP | FP | FN | Precision | Recall | F1 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 3 | 3 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| `CONTRADICTED` | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 |
| `INSUFFICIENT_CONTEXT` | 0 | 0 | 0 | 0 | 0.0000 | 0.0000 | 0.0000 |

### Confusion Matrix 5×5 (Hàng = Gold, Cột = Predicted)

| Gold \ Predicted | `SUPPORTED` | `CONTRADICTED` | `PARTIALLY_SUPPORTED` | `NOT_SUPPORTED` | `INSUFFICIENT_CONTEXT` | `ERROR/NONE` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `SUPPORTED` | 3 | 0 | 0 | 0 | 0 | 0 |
| `CONTRADICTED` | 0 | 0 | 0 | 0 | 0 | 0 |
| `PARTIALLY_SUPPORTED` | 0 | 0 | 0 | 0 | 0 | 0 |
| `NOT_SUPPORTED` | 0 | 0 | 0 | 0 | 0 | 0 |
| `INSUFFICIENT_CONTEXT` | 0 | 0 | 0 | 0 | 0 | 0 |

## 2. Breakdown theo nhóm lỗi pháp lý (`error_subtype`)

| Subtype | Gold Label | Đúng / Tổng | Accuracy / Recall | Lỗi thực thi |
| :--- | :--- | :---: | :---: | :---: |
| `S1_faithful_paraphrase` | `SUPPORTED` | 3/3 | 1.0000 | 0 |

## 3. Danh sách toàn bộ ca sai hoặc có lỗi thực thi (0/3 ca)

_Không có ca nào dự đoán sai hoặc lỗi thực thi._

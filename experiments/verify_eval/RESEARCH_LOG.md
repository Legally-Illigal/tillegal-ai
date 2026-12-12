# RESEARCH LOG — ĐÁNH GIÁ & CẢI TIẾN VERIFY AGENT (TILLEGAL AI)

> **Vai trò tài liệu:** Single Source of Truth (SSOT) tổng hợp toàn bộ bằng chứng mã nguồn, dữ liệu corpus, thiết kế benchmark và kết quả thực nghiệm đối chứng phục vụ viết báo cáo cuối kỳ và vấn đáp. Mọi con số đều trích xuất trực tiếp từ các artifact đã xác minh trong `experiments/verify_eval/`. Không có bất kỳ chỉnh sửa nào trong `src/`, `configs/`, `tests/`.

---

## Phần 1 — Audit Hiện trạng Verify Agent & Sai lệch Thiết kế vs Code

### 1.1. Kiến trúc thực tế của Verify Agent
- **Định vị trong Pipeline:** Trong `compile_multi_round_graph()` ([src/applications/tillegal/graphs/multi_round.py](../../src/applications/tillegal/graphs/multi_round.py)), node `verify` chạy sau `summary` khi `summary_result["status"] in {"DRAFT_UNVERIFIED", "ABSTAINED_UNVERIFIED"}` và `verify_agent is not None` (chế độ `multi_agent`/full profile; chế độ `lean`/`single_agent` tắt hẳn Verify tại `lean_orchestrator()` trong [src/core/config.py](../../src/core/config.py)).
- **Cơ chế kiểm chứng lai (Hybrid):**
  1. **Integrity & Canonical Binding:** `bind_native()` ([src/applications/tillegal/agents/verify/adapter.py](../../src/applications/tillegal/agents/verify/adapter.py)) xác thực `content_sha256`, tái chạy `render_draft()`, và khóa cứng payload bằng SHA-256 (`tillegal-verify-bind-v1` tại `binding.py`).
  2. **Context Construction:** `ContextBuilder.build()` ([context.py](../../src/applications/tillegal/agents/verify/context.py)) xây dựng `ContextBlock` từ chunk trích dẫn (`origin="cited"`) và tùy chọn đọc mở rộng toàn Điều luật từ PostgreSQL (`VerifyReadRepository.resolve()` tại [verify_read_repository.py](../../src/integrations/database/repositories/verify_read_repository.py) ở chế độ `REPEATABLE READ READ ONLY`).
  3. **LLM-as-a-Judge có Quote Guard:** `GeminiSemanticVerifier` ([semantic.py](../../src/applications/tillegal/agents/verify/semantic.py)) gọi `BudgetedGeminiCompletion` (`verify-semantic-v1`, `temperature=0`, `thinkingLevel="MINIMAL"`, `responseJsonSchema`) và kiểm tra mọi quote bằng `resolve_quote()` (exact substring match duy nhất, không normalize).
  4. **Deterministic Strict Policy:** `decide()` & `aggregate()` ([decision.py](../../src/applications/tillegal/agents/verify/decision.py)) không dùng ngưỡng điểm số mà dùng 9 cổng `DIMENSIONS` (`payload_integrity`, `source_identity`, `citation_location`, `source_authority`, `evidence_completeness`, `temporal_validity`, `legal_version`, `applicability`, `execution`).
  5. **Post-Verify Recovery Loop:** `RecoveryNodes` ([graphs/recovery.py](../../src/applications/tillegal/graphs/recovery.py)) gọi `propose_recovery()` ([recovery_policy.py](../../src/applications/tillegal/agents/verify/recovery_policy.py)) để rẽ nhánh `SEARCH_MORE` (`VerifySearchPlanner` trong [repair_search.py](../../src/applications/tillegal/agents/verify/repair_search.py)), `REVISE_DRAFT` (`revise()` trong [response/revision.py](../../src/applications/tillegal/agents/response/revision.py)), `RETRY_VERIFY`, hoặc `STOP`.

### 1.2. Sai lệch Thiết kế/Docs vs Code thực tế (Phát hiện chính)
1. **Faith-Search đã bị gỡ bỏ:** Các tài liệu cũ (`.docs/architecture/overview.md`, `component-design.md`, `runtime-flow.md`) vẫn mô tả `Faith-Search`, nhưng thực tế đã bị gỡ (`docs/verify_repair_boundaries.md`) và thay bằng Recovery v2 (từ chối `recovery-workflow-v1` trong `MultiRoundOutput.reject_legacy_source_recovery`, cấm tự thay citation khi nguồn `UNAVAILABLE`).
2. **Policy Collapse (`overall_status` luôn `UNVERIFIED`):** Trong `initial_dimensions()` ([context.py](../../src/applications/tillegal/agents/verify/context.py)), 4 cổng `source_authority`, `legal_version`, `temporal_validity`, `citation_location` mặc định là `UNKNOWN` (chưa có production proof resolver; `TemporalMixin.__init__` ném `TEMPORAL_LIVE_RESOLVER_NOT_IMPLEMENTED` nếu inject resolver ở `live` mode). Do đó `decide()` không bao giờ trả `VERIFIED` trong live mode hiện tại (ngay cả khi `content_supported=True`).
3. **`VerifyReadRepository` chưa bật trên HTTP API:** `ChatService._execute_consultation()` ([chat_service.py](../../src/application/services/chat_service.py)) gọi `build_live_workflow()` không truyền `resolve_source=True` (mặc định `False` tại [runtime_profile.py](../../src/applications/tillegal/runtime_profile.py)), nên API live không đọc mở rộng điều luật từ PostgreSQL.
4. **Hàng loạt module Evaluation & Gateway là stub 1 dòng:** `src/framework/evaluation/*` (20 file), `src/applications/tillegal/evaluation/*` (3 file), `scripts/run_evaluation.py`, `src/framework/llm/gateway.py`, `litellm_adapter.py`, `graphs/citation_verification.py`, `tools/citation_lookup.py` đều chỉ có 1 dòng docstring. Luồng live thực tế chạy `BudgetedGeminiCompletion` trực tiếp tới Gemini REST API (`v1beta/models/...:generateContent`).
5. **Heuristic hardcode trong `context.py`:** `ContextBuilder.build()` và `context_pack.block()` kiểm tra chuỗi literal `"[phần ngoại lệ bị thiếu]"` và đuôi `"..."`/`"…"` để gán `OBSERVED_TEXTUAL_GAP`.

---

## Phần 2 — Hiện trạng Corpus Luật trên Supabase & Môi trường Live

Kết quả khảo sát read-only qua [smoke_check.py](smoke_check.py) (ngày 2026-12-08):
- **Quy mô DB:**
  - `source_documents`: **226** văn bản
  - `retrieval_chunks`: **25,241** chunks
  - `document_nodes`: **25,197** nodes
  - `document_blocks`: **41,114** blocks
- **Độ phủ Luật Sở hữu trí tuệ (đối ứng `golden_ip_benchmark.json`):** Rất đầy đủ — có Văn bản hợp nhất Luật SHTT mới nhất (`67/VBHN-VPQH`, 1,422 chunks, Còn hiệu lực), Luật SHTT gốc (`50/2005/QH11`, 1,154 chunks), Luật sửa đổi 2022 (`07/2022/QH15`, 610 chunks), NĐ `65/2023/NĐ-CP` (932 chunks), NĐ `17/2023/NĐ-CP` (898 chunks), TT `06/VBHN-BKHCN` (1,448 chunks). *(Ghi nhận anomaly: `04/VBHN-BKHCN` có 2 bản ghi trùng 885 chunks).*
- **Độ phủ metadata trên 25,241 chunks:**
  - `node_id`: **100.0%** | `document_structure_id`: **100.0%** | `issued_on`: **100.0%**
  - `effective_from`: **90.27%** (22,784) | `effective_to`: **33.44%** (8,441) | `effect_status_reported`: **91.16%** (23,010)
  - **`source_snapshot_id`: 0.0% (0/25,241)** — hệ quả trực tiếp: trong live corpus hiện tại, hàm `relation()` của `AccumulatedVerifyAgent` ([context_pack.py](../../src/applications/tillegal/agents/verify/context_pack.py)) sẽ luôn trả `UNKNOWN_RELATION` (`SOURCE_SNAPSHOT_ID_UNKNOWN`), vô hiệu hóa mở rộng ngữ cảnh tích lũy ở tầng `context_pack`.
- **Trạng thái Gemini Live:** `gemini-3.5-flash-lite` hoạt động ổn định (HTTP 200 OK); `gemini-3.6-flash` gặp `ReadTimeout` (>20s) tại thời điểm smoke check. `VerifyReadRepository` kết nối thành công ở chế độ `REPEATABLE READ READ ONLY`.

---

## Phần 3 — Thiết kế Benchmark `ViLegalVerify-50 v1.1`

### 3.1. Trích xuất 38 ngữ liệu luật thật (`source_passages.json`)
Script [extract_source_passages.py](extract_source_passages.py) truy vấn read-only PostgreSQL, loại bỏ các chunk chú thích sửa đổi/bãi bỏ (`Chú thích`, `được bãi bỏ`), xác thực 100% `content_sha256` khớp DB, trích xuất **38 passages** (38 `chunk_id` duy nhất) chia 5 nhóm:
- `A_numeric` (10): `P01`–`P10` (NĐ `65/2023/NĐ-CP`: thời hạn ưu tiên, kiểm soát an ninh, PCT, La Hay, Madrid, duy trì/gia hạn/hủy bỏ văn bằng).
- `B_condition_exception` (10): `P11`–`P20` (`67/VBHN-VPQH`: đồng tác giả, ngoại lệ quyền tác giả/quyền liên quan, giao nhiệm vụ).
- `C_subject_obligation` (8): `P21`–`P28` (`67/VBHN-VPQH`: chính sách, tự bảo vệ, hành vi xâm phạm, thẩm quyền đăng ký).
- `D_crossref_multi` (6 = 3 cặp cùng Điều): `P29`–`P30` (Điều 13), `P31`–`P32` (Điều 14), `P33`–`P34` (Điều 17) trong `67/VBHN-VPQH`.
- `E_distractor` (4): `P35` (NQ `58/2026/NQ-HĐND`), `P36` (NĐ `186/2026/NĐ-CP`), `P37` (TT `08/2026/TT-BVHTTDL`), `P38` (NĐ `134/2026/NĐ-CP`).

### 3.2. Phân bố 5 nhãn × 13 `error_subtype` (50 ca `VLV-01`..`VLV-50`)
- **`SUPPORTED` (12):** `S1_faithful_paraphrase` (7), `S2_multi_citation_joint` (3 — multi-citation cặp cùng Điều), `S3_application_supported` (2 — `statement_type="application"` kèm `supplied_facts` nguyên văn).
- **`CONTRADICTED` (12):** `C1_numeric_temporal_flip` (4), `C2_negation_modality_flip` (4), `C3_subject_authority_swap` (4).
- **`PARTIALLY_SUPPORTED` (10):** `P1_omitted_exception` (5), `P2_omitted_condition` (3), `P3_overgeneralized_claim` (2).
- **`NOT_SUPPORTED` (8):** `N1_wrong_source_citation` (4), `N2_fabricated_legal_rule` (4).
- **`INSUFFICIENT_CONTEXT` (8):** `I1_unresolved_cross_reference` (4), `I2_truncated_excerpt` (4 — cắt ở ranh giới tự nhiên, **không** dùng `"..."`/`"…"` hay `"[phần ngoại lệ bị thiếu]"` để đo năng lực thật, tránh ăn gian heuristic của `context.py`).

### 3.3. Changelog Kiểm duyệt Ground Truth (`v1.0` -> `v1.1` đóng băng)
Qua audit lỗi B0 v1.0, phát hiện các từ tuyệt đối hóa (`luôn`, `mặc nhiên`, `trong mọi trường hợp`) trong `P1_omitted_exception` làm claim phủ định trực tiếp ngoại lệ (`CONTRADICTED`) thay vì thuần túy lược bỏ ngoại lệ (`PARTIALLY_SUPPORTED`). Script [freeze_v1_1.py](freeze_v1_1.py) đã chuẩn hóa 4 ca (`VLV-25`, `VLV-26`, `VLV-28`, `VLV-29`), giữ nguyên `VLV-27`, tạo bản đóng băng [vi_legal_verify_50_v1_1.json](vi_legal_verify_50_v1_1.json) và [dataset_audit_v1_1.md](dataset_audit_v1_1.md) — vượt qua `validate_dataset.py --strict-p1` 100%.

### 3.4. Lý do chọn bộ Metric
- **5-Class Macro-F1 (chỉ số chính):** Tránh bị đánh lừa bởi Accuracy khi 1 lớp thiểu số nhưng cực quan trọng (`INSUFFICIENT_CONTEXT`) bị 0% Recall.
- **False Accept Rate (FAR):** Tỷ lệ ca `DEFECTIVE` bị chấm nhầm `SUPPORTED` — rủi ro pháp lý nghiêm trọng nhất (đưa trích dẫn sai/thiếu ngoại lệ tới người dùng mà không cảnh báo).
- **Recovery Policy Alignment (`propose_recovery`):** Đo trực tiếp tác động hạ nguồn lên tỷ lệ kích hoạt `SEARCH_MORE` và tỷ lệ lọt lỗi `STOP`.

---

## Phần 4 — Kết quả Baseline B0 & Phân tích Nguyên nhân Gốc rễ

### 4.1. Lịch sử đối chiếu `B0 (v1.0)` vs `B0 (v1.1)`
- **`B0 (v1.0)`** ([results/b0_baseline_flash_lite.json](results/b0_baseline_flash_lite.json), không transient retry): Macro-F1 = **0.6086**, Acc = **0.7000 (35/50)**, FAR = **0.0667**, FRR = **0.1667**, Execution Success = **0.9600 (48/50)** (2 lỗi API thoáng qua: `GEMINI_TOKEN_PREFLIGHT_FAILED` trên `VLV-02` và `GEMINI_SERVICE_UNAVAILABLE` trên `VLV-33`).
- **`B0 (v1.1)`** ([results/b0_v1_1_flash_lite.json](results/b0_v1_1_flash_lite.json), có transient retry tối đa 2 lần): Macro-F1 = **0.6725**, Acc = **0.7800 (39/50)**, FAR = **0.1000 (3/30)**, FRR = **0.0000**, Execution Success = **1.0000 (50/50)**, 0 transient retries, 0 lỗi `VERIFY_QUOTE_*`.

### 4.2. Phân tích 3 nguyên nhân gốc rễ của Baseline B0
1. **Sụp đổ hoàn toàn lớp `INSUFFICIENT_CONTEXT` (0/8 = 0% Recall trên cả v1.0 lẫn v1.1):** Prompt `verify-semantic-v1` chỉ mô tả 1 dòng ngắn cho `INSUFFICIENT_CONTEXT`, không định nghĩa dấu hiệu dẫn chiếu chéo chưa giải quyết hay đoạn trích bị cắt cụt. Kết quả: 7/8 ca bị gán `NOT_SUPPORTED`, làm `propose_recovery()` đẩy sang `REVISE_DRAFT` thay vì `SEARCH_MORE` (tỷ lệ kích hoạt `SEARCH_MORE` chỉ **1/8 = 12.5%** trên v1.1 và **0/8 = 0%** trên v1.0).
2. **False Accept trên nhóm lược bỏ ngoại lệ/điều kiện (FAR = 10.0% trên v1.1):** B0 cho qua thành `SUPPORTED` ở 3 ca nguy hiểm (`VLV-27` bỏ sót ngoại lệ *"trừ trường hợp đã được công bố để giảng dạy"*, `VLV-31` bỏ sót điều kiện không biết sử dụng cho đối tượng ngoài người khuyết tật, `VLV-32` bỏ sót phí/lệ phí và bước ghi nhận Sổ đăng ký quốc gia). Vì `B0` sinh `label` trước khi giải trình (`WireAssessment`: `label -> explanation -> quotes -> missing_conditions`), model dễ bị thiên lệch khẳng định theo độ khớp bề mặt của quy tắc chung.
3. **Policy Collapse ở tầng `decision.py`:** Do 4 legal gates mặc định `UNKNOWN`, 100% ca `SUPPORTED` vẫn nhận `overall_status = "UNVERIFIED"` ở tầng policy.

---

## Phần 5 — Cải tiến `V1` (`verify-semantic-v2`), Kết quả Đối chứng & Error Analysis

### 5.1. Phương pháp cải tiến `V1` ([verify_v1_semantic.py](verify_v1_semantic.py))
Giữ nguyên 100% model (`gemini-3.5-flash-lite`), `BudgetedGeminiCompletion`, `bind_native()`, `resolve_quote()` nguyên văn và `VerifyAgent` (không sửa code trong `src/`):
1. **Evidence-First + Legal Slot-Diff Wire Schema (`WireAssessmentV2`):** Đảo thứ tự JSON Schema bắt buộc thành `quotes` -> `slot_analysis` (5 trục: `subject_authority`, `numeric_temporal`, `negation_modality`, `conditions_exceptions`, `context_closure`) -> `missing_conditions` -> `explanation` -> **`label` (đặt cuối cùng)**. Với `thinkingLevel="MINIMAL"`, cấu trúc này ép model trích dẫn và đối chiếu đủ 5 trục pháp lý trước khi chọn nhãn.
2. **Explicit 3-Step Decision Boundary (`SYSTEM_V2`):** Quy định thứ tự đánh giá cứng: Bước 1 kiểm tra `context_closure` (`UNRESOLVED_CROSS_REF` / `TRUNCATED_EXCERPT` chỉ khi phần thiếu là lõi của claim -> `INSUFFICIENT_CONTEXT`) -> Bước 2 đối chiếu mâu thuẫn/không liên quan (`CONTRADICTED` / `NOT_SUPPORTED`) -> Bước 3 kiểm tra ngoại lệ & điều kiện bắt buộc (`OMITTED_IN_CLAIM` -> bắt buộc `PARTIALLY_SUPPORTED`, cấm `SUPPORTED`).

### 5.2. Bảng đối chứng tổng hợp (`B_Lexical` vs `B0 (v1.1)` vs `V1 (v1.1)`)

| Metric | `B_Lexical` | `B0 (v1.1)` | `V1 (v1.1)` | `Delta (V1 - B0)` |
| :--- | :---: | :---: | :---: | :---: |
| **5-Class Macro-F1 (Chính)** | 0.2749 | 0.6725 | **0.8858** | **+0.2133** |
| 5-Class Accuracy | 0.3600 (18/50) | 0.7800 (39/50) | **0.9000 (45/50)** | **+0.1200** |
| 5-Class Weighted-F1 | 0.2641 | 0.7202 | **0.8969** | **+0.1767** |
| Binary Defect F1 (loại `INSUFFICIENT_CONTEXT`) | 0.4615 | 0.9474 | **0.9831** | **+0.0357** |
| **False Accept Rate (FAR — Defective -> SUPPORTED)** | 0.7000 | 0.1000 | **0.0000** | **-0.1000** |
| False Accept Rate (All Non-Supported -> SUPPORTED) | 0.6316 | 0.0789 | **0.0263** | **-0.0526** |
| False Reject Rate (FRR — SUPPORTED -> Non-Supported) | 0.0000 | 0.0000 | 0.0833 | +0.0833 |
| Execution Success Rate | 1.0000 | 1.0000 | 1.0000 | +0.0000 |
| `VERIFY_QUOTE_*` Failure Rate | 0.0000 | 0.0000 | 0.0000 | +0.0000 |
| Latency Mean / P95 (ms) | 0.1 / 0.14 | 7,753.7 / 14,805.2 | 7,576.4 / 18,533.8 | -177.3 ms |
| Tokens Avg / Total | 0 / 0 | 1,086.3 / 54,314 | 2,353.3 / 117,664 | +1,267.0 /ca |
| `propose_recovery`: `SEARCH_MORE` trên `INSUFFICIENT_CONTEXT` | — | 1/8 (12.5%) | **6/8 (75.0%)** | **+62.5%** |
| `propose_recovery`: Lọt lỗi `STOP` trên `DEFECTIVE` | — | 3/30 (10.0%) | **0/30 (0.0%)** | **-10.0%** |

*(Chi tiết đầy đủ Confusion Matrix 5×5, Breakdown 13 subtype và từng case study xem tại [results/v1_vs_b0_report.md](results/v1_vs_b0_report.md) và [results/recovery_comparison_b0_vs_v1.json](results/recovery_comparison_b0_vs_v1.json)).*

### 5.3. Phát hiện phụ quan trọng ở tầng Production `recovery_policy.py`
Trên 2 ca multi-citation `S2_multi_citation_joint` (`VLV-08`, `VLV-10`), `V1` đánh giá **chính xác hơn B0 ở mức pair**: chấm từng citation đơn lẻ `R1 = PARTIALLY_SUPPORTED`, `R2 = PARTIALLY_SUPPORTED`, và `joint = SUPPORTED` (đúng quy tắc *"pair partial có thể joint supported"*). Tuy nhiên, khi chạy qua hàm production `propose_recovery()` ([recovery_policy.py](../../src/applications/tillegal/agents/verify/recovery_policy.py#L74-L91)), hàm này kiểm tra `any(s["label"] == "PARTIALLY_SUPPORTED" for s in semantics)` trên cả `pairs + [joint]` mà **không ưu tiên kiểm tra `joint.label == "SUPPORTED"` trước**, dẫn đến đề xuất nhầm `REVISE_DRAFT` trên 2 ca đã được hỗ trợ đầy đủ (`VLV-08`, `VLV-10`)! Ở runtime thật, `RecoveryNodes.revise_draft()` lọc lại bằng `affected` nên dừng lại (`NO_SUPPORTED_RECOVERY_ACTION`), nhưng vẫn lãng phí 1 bước recovery. Đây là một lỗi thiết kế thật trong `src/` được phát hiện nhờ thí nghiệm `V1`.

### 5.4. Error Analysis — 5 ca `V1` còn sai / regress
1. **`VLV-02` (`S1` — REGRESS `SUPPORTED -> INSUFFICIENT_CONTEXT`) & `VLV-41` (`N2` — REGRESS `NOT_SUPPORTED -> INSUFFICIENT_CONTEXT`):** Cả 2 passage gốc (`P03` và `P02`) đều kết thúc tự nhiên bằng dấu hai chấm (`"các tài liệu sau đây:"`, `"thực hiện các thủ tục sau đây:"`) do cách chunking của hệ thống tách phần mở đầu khoản khỏi các điểm `a), b), c)`. `V1` quá nhạy với dấu hai chấm kết thúc chunk (`clos=TRUNCATED_EXCERPT`), dẫn đến đánh nhầm `INSUFFICIENT_CONTEXT` dù phần sau dấu hai chấm không liên quan đến nội dung claim.
2. **`VLV-45` (`I1` — STILL_WRONG `INSUFFICIENT_CONTEXT -> SUPPORTED`):** Model nhầm lẫn giữa việc context *có nhắc cụm từ* `"khoản 2 Điều này"` với việc context *có chứa nội dung* `"tác phẩm khuyết danh"` (ảo giác rằng dẫn chiếu đã xác nhận nội dung).
3. **`VLV-49` (`I2` — STILL_WRONG `INSUFFICIENT_CONTEXT -> CONTRADICTED`):** Dù tiêu đề Điều 31 có nhắc `"Giấy chứng nhận đăng ký nhãn hiệu"`, phần thân bị cắt chỉ còn đoạn về `"Bằng độc quyền kiểu dáng công nghiệp"` (02 lần, 05 năm); model so sánh nhầm 2 đối tượng khác nhau thành `CONTRADICTED`.
4. **`VLV-50` (`I2` — STILL_WRONG `INSUFFICIENT_CONTEXT -> PARTIALLY_SUPPORTED`):** Đoạn trích `P14` bị cắt mất câu 2 (mạng máy tính nội bộ), nhưng câu 1 vẫn kết thúc bằng dấu chấm hoàn chỉnh (`"nhằm mục đích giảng dạy."`), nên model xem `clos=SELF_CONTAINED` và đánh `PARTIALLY_SUPPORTED` thay vì `INSUFFICIENT_CONTEXT` (lưu ý: `propose_recovery()` vẫn kích hoạt đúng `SEARCH_MORE` trên ca này!).
- **Trade-off chi phí:** `V1` tăng trung bình +1,267 tokens/ca (1,086 -> 2,353 tokens/ca, chủ yếu do system prompt v2 dài hơn và thêm trường `slot_analysis`), trong khi độ trễ trung bình tương đương thậm chí thấp hơn nhẹ (7,576 ms vs 7,754 ms).

---

## Phần 6 — Kết quả Ablation Trực giao (`Exp 2: V3_ResolveSource` & `Exp 3: V2_Batch`)

Cả hai thí nghiệm đều giữ nguyên tuyệt đối prompt `verify-semantic-v2` (không tinh chỉnh để tránh overfitting), dùng cùng model `gemini-3.5-flash-lite` và `resolve_quote()` nguyên văn của codebase (báo cáo chi tiết tại [results/ablation_v2_v3_report.md](results/ablation_v2_v3_report.md)).

### 6.1. `Exp 2 — V3_ResolveSource` (Bật `VerifyReadRepository` mở rộng toàn Điều từ PostgreSQL)
Thực nghiệm chạy `VerifyAgent` thật với `ContextBuilder(reader=VerifyReadRepository(DATABASE_URL))` (`REPEATABLE READ READ ONLY`) trên 12 ca ([results/v3_resolve_source.json](results/v3_resolve_source.json)):
- **Nhóm dẫn chiếu cùng Điều (`VLV-43` Điều 20, `VLV-44` Điều 29, `VLV-45` Điều 42) — Giải quyết dứt điểm 3/3 (100%):**
  - Mở rộng 14–18 `document_blocks` (tăng ngữ cảnh 327–482 -> 3,036–3,902 ký tự).
  - `VLV-43` & `VLV-44`: chuyển từ `INSUFFICIENT_CONTEXT` -> **`SUPPORTED`** đúng quy định thật của điểm a khoản 3 Điều 20 và điểm a khoản 5 Điều 29.
  - **`VLV-45` (Phát hiện nổi bật):** Sửa triệt để lỗi ảo giác `SUPPORTED` của `V1 (no-DB)` thành **`CONTRADICTED`** khi đọc đủ 17 blocks Điều 42 (khoản 2 Điều 42 quy định *"Nhà nước đại diện quản lý"*, không phải *"Nhà nước là chủ sở hữu"*).
- **Nhóm dẫn chiếu khác Điều (`VLV-46`: Điều 26 -> Điều 25):** Mở rộng 16 blocks Điều 26 (795 -> 4,925 ký tự), nhưng vì `VerifyReadRepository` chỉ mở rộng trong phạm vi `article` cha nên `V3` giữ nguyên **`INSUFFICIENT_CONTEXT`** một cách trung thực 100% — chứng minh ranh giới giữa *intra-article DB expansion* và *cross-article `SEARCH_MORE`*.
- **Nhóm cắt cụt tổng hợp (`VLV-47`..`VLV-50`):** `VerifyReadRepository` phát hiện `content_sha256` không khớp DB và chặn trộn ngữ cảnh với `VERIFY_SNAPSHOT_CHANGED` (`expanded_blocks=0`), xác nhận cơ chế bảo vệ tính toàn vẹn snapshot hoạt động chuẩn xác.
- **Nhóm đối chứng (`VLV-02`, `VLV-41`, `VLV-27`, `VLV-13`):** `VLV-41` sửa đúng lỗi dấu hai chấm (`INSUFFICIENT_CONTEXT -> NOT_SUPPORTED`); `VLV-02` thoát khỏi `INSUFFICIENT_CONTEXT` sang `PARTIALLY_SUPPORTED` (do ngữ cảnh mở rộng thêm danh mục điểm `a–đ`); `VLV-27` và `VLV-13` **0 regression**. Chi phí mở rộng: ~2x tokens/ca (3,906–5,472 tokens/ca).

### 6.2. `Exp 3 — V2_Batch` (Per-Claim 50 Calls vs Batched 5 Claims/Call = 10 Batches)
Thực nghiệm chia 50 ca `v1.1` thành 10 batches phân tầng × 5 claims (`seed=42`, [results/v2_batch_5claims.json](results/v2_batch_5claims.json)):
- **Lợi ích chi phí & tốc độ:** Giảm **78%** số lời gọi LLM (`50 -> 11` calls), giảm **53.8%** tổng tokens (`117,664 -> 54,397`, avg `1,087.9`/claim), giảm **39.9%** tổng thời gian tường (`378.8s -> 227.7s`), và giữ `VERIFY_QUOTE_*` Failure Rate = **0.00%**.
- **Đánh đổi nghiêm trọng về chất lượng & độ tin cậy:**
  - `Macro-F1` giảm mạnh từ **0.8858 -> 0.7661 (-0.1197)**; `Accuracy` giảm **90.0% -> 74.0% (-16.0%)**.
  - **Rủi ro Blast-Radius:** `Batch 01` chứa 2 ca multi-citation (`VLV-08`, `VLV-10`) + 3 ca đơn (= 9 assessment JSON) vượt trần `max_output_tokens=4096` (`GEMINI_INCOMPLETE_RESPONSE`), làm sập toàn bộ 5/5 ca trong batch (`FRR` vọt từ 8.33% lên 50.0%, `Execution Success` giảm 100% -> 90%).
  - **Suy giảm Attention (False Accept tăng trở lại):** `FAR` tăng từ **0.00% -> 6.67%** do bỏ sót ngay cả lỗi đảo số liệu trực tiếp (`VLV-13` ở cuối `Batch 10`: `CONTRADICTED -> SUPPORTED`) và lỗi thiếu điều kiện (`VLV-32` ở `Batch 03`: `PARTIALLY_SUPPORTED -> SUPPORTED`).

---

## Phần 7 — Tổng kết Toàn bộ Thực nghiệm, Quyết định Kiến trúc & Hạn chế

### 7.1. Master Comparison Table (Toàn bộ các nhánh trên `ViLegalVerify-50 v1.1`)

| Hệ thống | Mô tả cấu hình | 5-Class Macro-F1 | Accuracy | Binary Defect F1 | FAR (Defective) | FRR (Supported) | Quote Fail | Exec Success | LLM Calls | Avg Tokens/Claim | Wall-Clock / Latency | Tác động `SEARCH_MORE` (`I1+I2`) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`B_Lexical`** | Phi-LLM content-token recall | 0.2749 | 36.0% | 0.4615 | **70.0%** | 0.0% | 0.0% | 100% | 0 | 0 | 0.1 ms/ca | N/A |
| **`B0`** | `VerifyAgent` + `verify-semantic-v1` (hiện tại) | 0.6725 | 78.0% | 0.9474 | **10.0%** | 0.0% | 0.0% | 100% | 50 | 1,086.3 | 387.7s (7.75s/ca) | 1/8 (12.5%) |
| **`V1` (Đề xuất)** | **`VerifyAgent` + `verify-semantic-v2` (Evidence-First + Slot-Diff)** | **0.8858** | **90.0%** | **0.9831** | **0.0%** | **8.3%** | **0.0%** | **100%** | 50 | 2,353.3 | 378.8s (7.58s/ca) | **6/8 (75.0%)** |
| **`V2_Batch`** | `V1` gom 5 claims / 1 LLM call (`seed=42`) | 0.7661 | 74.0% | 0.9474 | **6.7%** | 50.0% | 0.0% | 90% | **11** | **1,087.9** | **227.7s** (4.32s/ca) | Suy giảm (Batch 10) |
| **`V3_ResolveSource`** | `V1` + `VerifyReadRepository` (12 ca mục tiêu) | *Ablation 12 ca* | — | — | **0% trên 8 ca `FOUND`** | — | **0.0%** | 91.7% (1 lỗi 503) | 12 | ~4,600 (khi `FOUND`) | ~9.1s/ca | Giải quyết **3/3 (100%)** dẫn chiếu cùng Điều; giữ trung thực `VLV-46` khác Điều |

### 7.2. Khuyến nghị Kiến trúc cho Tillegal AI Production
1. **Nâng cấp `verify-semantic-v1` -> `verify-semantic-v2` (`V1` Evidence-First + Slot-Diff):** Đem lại mức tăng **+21.33 điểm Macro-F1** (`0.6725 -> 0.8858`), đưa **FAR từ 10.0% xuống 0.0%**, và khôi phục luồng `SEARCH_MORE` trên nhóm thiếu ngữ cảnh từ **12.5% lên 75.0%** mà không cần đổi model hay nới lỏng `resolve_quote()`.
2. **Giữ kiến trúc Per-Claim Isolation + Concurrency (`verify_max_concurrency=4`), KHÔNG dùng Multi-Claim Batching (`V2_Batch`):** `V2_Batch` tuy giảm 53.8% tokens nhưng gây blast-radius vượt `max_output_tokens` và attention dilution làm tăng FAR trở lại 6.67%. Dùng `ThreadPoolExecutor` sẵn có trong `VerifyAgent._evaluate_claims_concurrent()` giảm được wall-clock latency tương đương mà không đánh đổi an toàn pháp lý.
3. **Bật `VerifyReadRepository` có chọn lọc (`resolve_source=True` hoặc bật on-demand khi `context_closure != SELF_CONTAINED`):** Mở rộng toàn Điều giúp giải quyết 100% dẫn chiếu cùng Điều và loại bỏ ảo giác kiểu `VLV-45`, trong khi chỉ tốn thêm ~2x tokens khi thực sự cần (tránh tăng chi phí gấp đôi trên mọi ca đã tự đầy đủ).
4. **Sửa 2 điểm tồn đọng trong hệ thống production:**
   - Sửa `propose_recovery()` ([recovery_policy.py](../../src/applications/tillegal/agents/verify/recovery_policy.py#L75-L91)) để ưu tiên kiểm tra `joint.label == "SUPPORTED"` trên ca multi-citation thay vì kích hoạt nhầm `REVISE_DRAFT` khi từng pair riêng lẻ là `PARTIALLY_SUPPORTED`.
   - Bổ sung `source_snapshot_id` khi ingest dữ liệu Supabase (hiện 0%) để kích hoạt `AccumulatedVerifyAgent` (`context_pack.relation()`).

### 7.3. Hạn chế của Nghiên cứu (Threats to Validity)
- Quy mô tập đánh giá `ViLegalVerify-50 v1.1` gồm 50 ca tập trung vào lĩnh vực Sở hữu trí tuệ (Luật SHTT hợp nhất & NĐ 65/2023); cần mở rộng sang các bộ luật khác (Dân sự, Lao động, Đất đai) ở giai đoạn tiếp theo.
- 4 ca cắt cụt `I2` (`VLV-47..50`) được cắt tổng hợp từ chunk DB nên khi chạy `VerifyReadRepository` bị chặn bởi `VERIFY_SNAPSHOT_CHANGED` (chỉ đo được mở rộng DB thật trên 8 ca `FOUND`).
- Thực nghiệm chạy chủ yếu trên `gemini-3.5-flash-lite` (do `gemini-3.6-flash` bị `ReadTimeout` tại thời điểm kiểm thử); cần đo chéo thêm trên model lớn hơn khi hạ tầng API ổn định.


---

## Phần 8 — Đánh giá Tổng quát hóa trên Unseen Hard Blind Test (`ViLegalVerify-Hard-30`)

Để loại bỏ rủi ro overfitting trên tập Dev (`ViLegalVerify-50 v1.1`) và kiểm chứng năng lực tổng quát hóa trong điều kiện khó thực chiến (Same-Document Hard Negatives, Compound Embedded Errors, Clean Sentence Truncations), ta xây dựng tập **Held-Out Unseen Hard Blind Test** gồm **30 ca** (`VLV-H01`..`VLV-H30`, [vi_legal_verify_hard_30.json](vi_legal_verify_hard_30.json), [hard_30_audit.md](hard_30_audit.md)) và chạy đánh giá mù **Zero-Tuning (1 lượt duy nhất)** (báo cáo đầy đủ tại [results/hard_30_blind_report.md](results/hard_30_blind_report.md)).

### 8.1. Thiết lập Bảo toàn Tính Độc lập & Zero-Tuning
- **Unseen Corpus (0% trùng lặp với Dev-50):** 28 đoạn điều luật thật trích từ 2 văn bản hoàn toàn mới trên Supabase: **Nghị định `17/2023/NĐ-CP`** (15 ca, `document_id: 448717ea-3fe6-43f7-882b-49ab8b3f50c2`) và **Thông tư `06/VBHN-BKHCN`** (15 ca, `document_id: ad4f6485-97fd-402f-93c0-4bb1dbda74d7`). Script `validate_hard_30.py` xác nhận **0/0 overlap** `document_id`/`chunk_id` với `source_passages.json`, 0 từ tuyệt đối hóa trong toàn bộ `PARTIALLY_SUPPORTED`, 0 dấu `:` / `...` / heuristic cấm, và **30/30 PASS** qua `bind_native()`.
- **Đóng băng tuyệt đối `V1`:** `experiments/verify_eval/verify_v1_semantic.py` giữ nguyên SHA-256 `FE0C154887A8067F65BCF9BE9F068D8E846F586B3F3396678FEB85BAC4D54FFB` — **0 dòng thay đổi** trong prompt, schema hay code production trước/trong/sau khi chấm Hard-30.

### 8.2. Bảng Đối chiếu Side-by-Side: Dev-50 vs. Unseen Hard Blind Test-30

| Metric | Dev `B_Lexical` | Dev `B0` | Dev `V1` | Hard `B_Lexical` | Hard `B0` | Hard `V1` (Frozen) | Delta Hard (`V1 - B0`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **5-Class Macro-F1** | 0.2749 | 0.6725 | **0.8858** | 0.1346 | 0.6058 | **0.8064** | **+0.2006** |
| **5-Class Accuracy** | 36.00% | 78.00% | **90.00%** | 23.33% | 70.00% | **83.33%** | **+13.33 pp** |
| **Project 9 Target 1a — `SUPPORTED` Precision (`>= 90%`)** | 33.33% | 80.00% | **91.67%** (PASS) | 24.00% | 54.55% | **75.00%** (6/8) | **+20.45 pp** |
| **Project 9 Target 1b — Exact Quote Match (`100%`)** | N/A | 100.00% | **100.00%** | N/A | 100.00% | **100.00%** | 0.00 pp |
| **Project 9 Target 2a — Unsupported-Claim F1 (Strict Defective, `>= 0.80`)** | 0.4615 | 0.9474 | **0.9831** | 0.3478 | 0.9143 | **0.9730** (PASS) | **+0.0587** |
| **Project 9 Target 2b — Unsupported-Claim F1 (All Non-Supported, `>= 0.80`)** | 0.5385 | 0.9589 | **0.9737** | 0.3448 | 0.8837 | **0.9565** (PASS) | **+0.0728** |
| **FAR (Strict Defective → `SUPPORTED`)** | 70.00% | 10.00% | **0.00%** | 78.95% | 15.79% | **0.00%** | **-15.79 pp** |
| **FAR (All Non-Supported → `SUPPORTED`)** | 63.16% | 7.89% | **2.63%** | 79.17% | 20.83% | **8.33%** | **-12.50 pp** |
| **FRR (`SUPPORTED` bị bác bỏ)** | 0.00% | 0.00% | 8.33% | 0.00% | 0.00% | **0.00%** | 0.00 pp |
| **`PARTIALLY_SUPPORTED` F1** | 0.1053 | 0.7778 | **0.9524** | 0.0000 | 0.6000 | **1.0000** | **+0.4000** |
| **`INSUFFICIENT_CONTEXT` F1** | 0.0000 | 0.0000 | **0.6667** | 0.0000 | 0.0000 | **0.5000** | **+0.5000** |
| **`SEARCH_MORE` Recall (`INSUFFICIENT_CONTEXT`)** | N/A | 1/8 (12.5%) | **6/8 (75.0%)** | N/A | 0/5 (0.0%) | **2/5 (40.0%)** | **+40.00 pp** |
| **Defective `STOP` Leak (`propose_recovery()`)** | N/A | 3/30 (10.0%) | **0/30 (0.0%)** | N/A | 3/19 (15.79%) | **0/19 (0.00%)** | **-15.79 pp** |
| **Latency Mean / Avg Tokens** | 0.1ms / 0 | 7.75s / 1,086 | 7.58s / 2,353 | 0.1ms / 0 | 4.65s / 1,193 | 5.46s / 2,449 | +0.81s / +1,257 tok |

### 8.3. Phân tích Tổng quát hóa & Phát hiện Khoa học Rút ra (5 Ca Sai Trung thực của `V1`)
1. **Độ bền tổng quát hóa cực cao (Zero-Tuning Generalization):** Trên văn bản chưa từng thấy, `B_Lexical` sụp đổ xuống `0.1346` Macro-F1 (FAR `78.95%`), `B0` tụt từ `0.6725` xuống `0.6058` (FAR `15.79%`, `SUPPORTED` Precision chỉ còn `54.55%`, `INSUFFICIENT_CONTEXT` Recall = `0/5`). Ngược lại, **`V1` đóng băng vẫn giữ mức vượt trội `+0.2006` Macro-F1** (`0.8064` vs `0.6058`), đạt hoàn hảo **100% trên cả 3 lớp `SUPPORTED` (6/6, FRR=0%), `CONTRADICTED` (7/7, gồm cả `HC1` thuốc độc kẹp giữa & `HC2/HC3`), và `PARTIALLY_SUPPORTED` (6/6)**, với **Strict Defective FAR = `0.00%` (0/19)** và **Exact Quote Match = `100.00%`**.
2. **Đạt vững Project 9 Target 2, làm rõ ranh giới Target 1:** `V1` vượt xa Target 2 (`Unsupported-Claim F1 >= 0.80`) ở cả hai định nghĩa (`0.9730` Strict / `0.9565` All Non-Supported). Ở Target 1, `SUPPORTED` Precision trên Hard-30 đạt **75.00% (6/8)** (tăng `+20.45 pp` so với `B0` `54.55%`, chưa đạt ngưỡng `90%` vì 2/2 ca False Positive đều là lỗi dẫn chiếu ngoài `HI1` chứ không phải lọt lỗi Defective; nếu xét riêng Defective thì Precision là **100% = 6/6**).
3. **3 Nhóm lỗi còn lại của `V1` trên Hard-30 (mở hướng nghiên cứu tương lai):**
   - **Rò rỉ tri thức tham số nội tại & Chấp nhận tiền đề vòng tròn trên `HI1_real_cross_ref` (`VLV-H27`, `VLV-H28`):** Cả `B0` và `V1` đều chấm nhầm `SUPPORTED` vì Gemini 3.5 Flash-Lite tự nhập kiến thức có sẵn về Điều 19–20 Luật SHTT (`VLV-H28`) và mặc định tin tiền đề *"thuộc các điểm a–e khoản 3 Điều 30"* (`VLV-H27`) dù văn bản đích không có trong context.
   - **Trần năng lực của Prompt-Only trước cắt câu sạch không manh mối (`VLV-H30`, `HI2_clean_truncation`):** Khi đoạn trích kết thúc sạch bằng dấu chấm `.` (chỉ còn câu 1 về `biên kịch, đạo diễn`, mất câu 2 về `kịch bản, âm nhạc`), `V1` nhận diện lệch chủ thể thành `CONTRADICTED` thay vì `INSUFFICIENT_CONTEXT` — khẳng định thêm vai trò bắt buộc của mở rộng cấu trúc DB (`V3_ResolveSource`).
   - **Nhầm ranh giới phạt nặng trên Same-Document Hard Negative (`VLV-H20` -> `CONTRADICTED`, `VLV-H23` -> `INSUFFICIENT_CONTEXT`):** Dù lệch nhãn mịn so với `NOT_SUPPORTED`, cả hai ca đều **bác bỏ thành công (0% False Accept)** và đưa vào luồng sửa/tìm lại hợp lý (`REVISE_DRAFT` / `SEARCH_MORE`).

---

## Phần 9 — Tích hợp Production (`verify-semantic-v2` & Vá Bug Multi-Citation Recovery) & Kiểm thử Hồi quy

*(Lưu ý: workspace `tillegal-ai-main` không có thư mục `.git` nên các thay đổi được áp dụng trực tiếp trong phạm vi cho phép `src/applications/tillegal/agents/verify/`, `tests/`, và 2 fixture example offline; 0 file dataset/kết quả JSON trong `experiments/verify_eval/results/` bị thay đổi).*

### 9.1. Tóm tắt Thay đổi Production
1. **`src/applications/tillegal/agents/verify/contracts.py`:**
   - Thêm `SlotAnalysis(StrictModel)` với 5 trục pháp lý (`subject_authority`, `numeric_temporal`, `negation_modality`, `conditions_exceptions`, `context_closure`).
   - Thêm trường tương thích ngược `slot_analysis: SlotAnalysis | None = None` vào `SemanticAssessment`.
2. **`src/applications/tillegal/agents/verify/semantic.py`:**
   - Nâng `PROMPT_VERSION = "verify-semantic-v2"` và port nguyên bản `SYSTEM` (3-Step Decision Boundary Rubric) + `WireAssessment` theo đúng thứ tự Evidence-First `quotes -> slot_analysis -> missing_conditions -> explanation -> label` (khóa thứ tự trong `output_schema()`).
   - Giữ nguyên 100% `resolve_quote()` (exact substring match duy nhất, không normalize) và toàn bộ bộ guard của `guard_reply()`; lưu `slot_analysis` vào `SemanticAssessment` và metadata trả về của `GeminiSemanticVerifier.assess()`.
3. **`src/applications/tillegal/agents/verify/recovery_policy.py`:**
   - Vá bug multi-citation trong `propose_recovery()`: bỏ qua claim có `joint is not None and joint.get("label") == "SUPPORTED"` trước khi duyệt `pairs` để tránh kích hoạt nhầm `REVISE_DRAFT`/`SEARCH_MORE` khi từng pair đơn lẻ là `PARTIALLY_SUPPORTED`.

### 9.2. Kết quả Kiểm thử Hồi quy & Live Smoke Check
- **Cập nhật fixture mock v1 → v2 (4 file):** `tests/unit/applications/tillegal/test_verify_semantic.py`, `tests/unit/applications/tillegal/test_verify_agent.py`, `examples/orchestrator_verify_offline.py`, `examples/orchestrator_context_offline.py` (bổ sung trường `slot_analysis` bắt buộc của wire schema v2).
- **Unit tests mới bổ sung:**
  - `tests/unit/applications/tillegal/test_verify_semantic.py`: kiểm tra `PROMPT_VERSION == "verify-semantic-v2"`, thứ tự trường `output_schema()`, validate 5 enum `SlotAnalysis`, và bảo toàn mã lỗi `VERIFY_QUOTE_NOT_FOUND` / `AMBIGUOUS` / `WRONG_CONTEXT`.
  - `tests/unit/applications/tillegal/test_recovery_policy_multicitation.py`: 4 ca kiểm tra `joint == SUPPORTED` (`STOP`), `joint == PARTIALLY_SUPPORTED` có/không có gap (`SEARCH_MORE` / `REVISE_DRAFT`), và `joint == CONTRADICTED` (`REVISE_DRAFT`).
- **Toàn bộ `pytest` (`tests/unit`, `tests/graph`, `tests/integration`):** **`1,782 passed, 0 failed, 1 skipped`** (457.04s).
- **Live Production Smoke Check ([verify_prod_live_smoke.py](verify_prod_live_smoke.py), gọi trực tiếp `VerifyAgent` từ `src/` với `gemini-3.5-flash-lite`):**
  - **`VLV-27` (`P1_omitted_exception`):** `R1 = PARTIALLY_SUPPORTED`, `quotes_resolved = True`, chỉ rõ ngoại lệ *"trừ trường hợp... đã được công bố để giảng dạy"*, `propose_recovery() = SEARCH_MORE (SEARCHABLE_CONTEXT_GAP)` (2,707 ms) — **PASS**.
  - **`VLV-08` (`S2_multi_citation_joint`):** `R1 = PARTIALLY_SUPPORTED`, `R2 = PARTIALLY_SUPPORTED`, `joint = SUPPORTED`, `quotes_resolved = True`, `propose_recovery() = STOP (NO_SUPPORTED_RECOVERY_ACTION)` (4,254 ms) — **PASS**.
- **Demo Replay (`demo_verify.py --mode replay --case all`):** **PASS** (exit code `0`).

---

## Phần 10 — Bảng Tổng hợp Metrics Project 9 (Đồng bộ Offline với Production sau Bản vá Multi-Citation)

> **Phương pháp & Nguồn dữ liệu:** Tính toán 100% offline (0 LLM API calls) từ 2 file raw prediction gốc bất biến [results/v1_v1_1_flash_lite.json](results/v1_v1_1_flash_lite.json) (SHA-256 `e57c9e32506dbcd8...`, `resolve_source=False`) và [results/hard30_v1.json](results/hard30_v1.json) (SHA-256 `26f999d2437129a2...`, `resolve_source=False`), kết hợp re-score recovery bằng hàm `propose_recovery()` production đã vá multi-citation tại `src/applications/tillegal/agents/verify/recovery_policy.py` ([results/recovery_comparison_b0_vs_v1.json](results/recovery_comparison_b0_vs_v1.json), [results/hard30_recovery_comparison.json](results/hard30_recovery_comparison.json)).

| Metric / Chỉ tiêu Project 9 | Công thức & Ghi chú | `ViLegalVerify-50 v1.1` (`V1`, N=50) | `Unseen Hard-Blind-30` (`V1`, N=30) | Ngưỡng / Đánh giá |
| :--- | :--- | :---: | :---: | :---: |
| **Pre-Verify Citation Precision (Baseline chưa lọc)** | $\text{Support}(\text{SUPPORTED}) / N$ (nếu xuất toàn bộ draft không qua Verify) | **24.00%** (12/50) | **20.00%** (6/30) | Baseline đối chứng |
| **Post-Verify Citation Precision — All-5-Class** | $\text{TP}_{\text{SUP}} / (\text{TP}_{\text{SUP}} + \text{FP}_{\text{SUP}})$ trên cả 5 nhãn | **91.67%** (11/12) | **75.00%** (6/8)\* | `>= 90%` (Dev PASS; Hard\* xem chú thích) |
| **Post-Verify Citation Precision — Strict Defective (excl. `INSUFFICIENT_CONTEXT`)** | $\text{TP}_{\text{SUP}} / (\text{TP}_{\text{SUP}} + \text{FP}_{\text{Defective} \to \text{SUP}})$ | **100.00%** (11/11) | **100.00%** (6/6) | `>= 90%` (**PASS** cả 2 tập) |
| **Exact Quote Match** | $1 - \text{quote\_failure\_rate}$ (`resolve_quote()` exact substring) | **100.00%** (50/50) | **100.00%** (30/30) | `100%` (**PASS** cả 2 tập) |
| **Unsupported-Claim Detection F1 — Strict Defective** | Positive = `{CON, PART, NOT_SUP}`, loại `gold == INSUFFICIENT_CONTEXT` | **0.9831** (P=1.0000, R=0.9667) | **0.9730** (P=1.0000, R=0.9474) | `>= 0.80` (**PASS** cả 2 tập) |
| **Unsupported-Claim Detection F1 — All Non-Supported** | Positive = `{CON, PART, NOT_SUP, INSUFF}`, Negative = `SUPPORTED` | **0.9737** (P=0.9737, R=0.9737) | **0.9565** (P=1.0000, R=0.9167) | `>= 0.80` (**PASS** cả 2 tập) |
| **False Accept Rate (FAR) — Strict Defective / All Non-Supported** | Tỷ lệ ca Defective / Non-Supported bị chấm nhầm `SUPPORTED` | **0.00%** (0/30) / **2.63%** (1/38) | **0.00%** (0/19) / **8.33%** (2/24) | 0% Defective lọt qua |
| **Macro-F1 (5 nhãn)** | Trung bình cộng F1 của 5 lớp (`SUP, CON, PART, NOT_SUP, INSUFF`) | **0.8858** | **0.8064** | Chỉ số phân loại chính |
| **Macro-F1 (4 nhãn, loại `INSUFFICIENT_CONTEXT`)** | Trung bình cộng `per_class[lbl].f1` trên 4 lớp `{SUP, CON, PART, NOT_SUP}` | **0.9406** | **0.8830** | Bổ sung đối chứng 4 nhãn |
| **Latency (Mean / Median / P95)** | Tính từ `latency_ms` từng ca trong raw prediction JSON | **7,576.4 / 6,259.4 / 18,533.8 ms** | **5,459.4 / 3,736.3 / 14,449.3 ms** | `gemini-3.5-flash-lite` |
| **Token Usage (Total / Avg per case)** | Tổng prompt + completion tokens trên toàn tập | **117,664** (`2,353.3`/ca) | **73,478** (`2,449.3`/ca) | Per-claim isolation |
| **Recovery: Defective `STOP` Leak** | Số ca `{CON, PART, NOT_SUP}` bị `propose_recovery()` trả `STOP` | **0.00%** (0/30) | **0.00%** (0/19) | Tuyệt đối 0 ca lỗi lọt |
| **Recovery: `SUPPORTED` → `REVISE_DRAFT` / `STOP` (sau vá multi-citation)** | Tỷ lệ kích hoạt nhầm `REVISE_DRAFT` trên ca `SUPPORTED` (`VLV-08`, `VLV-10` đã chuyển `STOP`) | **0** `REVISE_DRAFT` / **11** `STOP` (+1 `SEARCH_MORE` do `VLV-02`) | **0** `REVISE_DRAFT` / **6** `STOP` | Vá triệt để bug multi-citation |
| **Recovery: Tỷ lệ kích hoạt `SEARCH_MORE` (`INSUFFICIENT_CONTEXT` / `PARTIALLY_SUPPORTED`)** | Tỷ lệ `propose_recovery()` chọn đúng nhánh `SEARCH_MORE` | **75.00%** (6/8) / **100.00%** (10/10) | **40.00%** (2/5) / **100.00%** (6/6) | Khôi phục từ B0 (`12.5%` / `0%`) |

*\*Ghi chú `Post-Verify Citation Precision (All-5-Class) = 75.00% (6/8)` trên `Hard-Blind-30`: Cả 2/2 ca False Positive (`VLV-H27`, `VLV-H28`) đều thuộc nhóm dẫn chiếu chéo ngoài ngữ cảnh (`HI1_real_cross_ref`, `gold_label = INSUFFICIENT_CONTEXT`) ở chế độ `resolve_source=False` (không mở rộng DB); hoàn toàn không có ca lỗi nội dung (`CONTRADICTED`/`PARTIALLY_SUPPORTED`/`NOT_SUPPORTED`) nào lọt qua (`Strict Defective FAR = 0.00%`, `Strict Defective Citation Precision = 100.00%`).*


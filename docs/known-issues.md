# Known issues — cần sửa sau

> Ghi nhận ngày 2026-12-25 sau phiên test truy vấn thực tế (corpus 5 văn bản topic 32, parser v10).
> Pipeline crawl/parser/retrieval đã xác minh khỏe mạnh; 2 vấn đề dưới đây nằm ở tầng query/profile.

---

## Issue 1: Temporal (quá khứ / tương lai) chưa được xử lý ở query agent

### Hiện tượng
Câu hỏi "Luật sửa đổi, bổ sung một số điều của Luật SHTT 2026 có hiệu lực từ ngày nào và sửa đổi những điều nào?"
→ trả "chưa có đủ căn cứ" dù văn bản (Luật 61/2026) đã crawl và index đúng.

### Nguyên nhân
- `as_of_date` là **một giá trị duy nhất** cho toàn truy vấn, default = hôm nay
  (`src/application/services/chat_service.py:107`, `src/api/schemas/chat.py:26`).
- SQL retrieval lọc chặt: `effective_from <= as_of_date < effective_to`
  (`migrations/20261205010000_exclusive_effective_to.sql`) → văn bản **chưa hiệu lực**
  (Luật 61/2026: `effective_from = 2027-03-01`) bị loại khỏi retrieval — chính văn bản
  cần để trả lời "khi nào có hiệu lực / sửa đổi gì" không bao giờ truy được ở hiện tại.
- Văn bản **hết hiệu lực một phần** cũng gặp tương tự theo chiều ngược lại.
- Query agent bị cấm tự đặt as_of_date (đúng thiết kế), nhưng **không có cơ chế fallback**
  khi judge trả INSUFFICIENT vì thiếu văn bản ở tương lai/quá khứ
  (`src/applications/tillegal/agents/query/prompts.py` — `temporal_mentions` chỉ trích nguyên văn, không dùng được).
- BE/FE hiện **không truyền as_of_date**: `ConsultationPayload` (tillegal-be
  `AiServiceClient.cs:179`) chỉ có prompt/workflow_mode/history; FE không có field gửi lên
  → người dùng không thể chọn "xem luật tại ngày X". Đã test truyền `as_of_date: 2027-06-01`
  thẳng API → trả đúng 7 citations từ Điều 1 Luật 61/2026.

### Hướng sửa đề xuất
1. BE/FE truyền `as_of_date` (2 mảnh nhỏ: record C# + FE body) — giúp case "nhìn về tương lai".
2. Retrieval 2 lớp: strict temporal filter trước; nếu 0 hits / judge INSUFFICIENT do thiếu
   văn bản thì mở rộng window (bao gồm văn bản chưa hiệu lực / đã hết hiệu lực) và đánh dấu
   `legal_validity` tương ứng để summary giải thích rõ.
3. Cho phép judge `next_queries` gợi ý temporal expansion thay vì chỉ đổi từ khóa.

---

## Issue 2: Latency thực tế ~1 phút / câu hỏi

### Số liệu đo được (run thật 2026-12-25, lean/single_agent)
| Stage | Thời gian | Ghi chú |
|---|---|---|
| query (Gemini) | 1.4s | |
| search (BM25 RPC + hydration) | 2.7s | |
| accumulate | 0.07s | |
| **judge (Gemini)** | **22.1s** | **call thực tế chỉ 2.2s** (telemetry `latency_ms=2205`) |
| summary (Gemini) | 6.6s | |

→ ~96% latency là LLM stage, nhưng phần lớn **không phải thời gian model chạy**.

### Nguyên nhân chính
1. **`GenerationPacer(rpm=12)` cứng** — `src/framework/llm/providers/generation_pacing.py:13`:
   `interval = 60/12 + 0.05 = 5.05s` sleep giữa **mọi** call Gemini, process-wide,
   áp cho cả path serving (`SHARED_BATCH_PACER` được wire vào query/judge/summary —
   `runtime_profile.py:151-165`). Designed cho "free-tier batch workflow", không hợp cho API tương tác.
2. **Judge batch tách nhiều call** — `judge_context_mode: batch` chia evidence thành nhiều
   batch assess tuần tự → mỗi call thêm ≥5.05s pacing + ~2.2s model. Judge 22s ≈ 3 batch.
3. **Số call LLM tổng**: query + N batch judge + summary (+ verify khi bật full profile) —
   mỗi call đóng góp ≥5s pacing. Concurrency nhiều user thì slot queue dài thêm.
4. BE gọi `workflow_mode=single_agent` → lean profile (1 round search, verify off) —
   đã tối ưu số round nhưng chưa chạm được pacing.

### Hướng sửa đề xuất
1. **RPM configurable** qua env/config (vd `GEMINI_GENERATION_RPM`), raise cho serving
   (flash-lite free tier ~30 RPM, paid cao hơn) hoặc skip pacer cho non-batch path.
2. **Giảm số call judge**: với evidence nhỏ (≤ top_k=5 chunks) chạy 1 call duy nhất,
   không tách batch (`judge_context_mode: selection` hoặc ngưỡng token trước khi batch).
3. Cân nhắc `top_k 5 → 3-4` để thu nhỏ judge input (hiện lên tới 16k tokens).
4. Summary streaming token-by-token nếu muốn giảm cảm nhận "first content token"
   (hiện nội dung chỉ về sau khi cả pipeline xong).

### Phương án tăng tải LLM (đánh giá 2026-12-25)

Bối cảnh: quota hiện tại ~15 req/phút là **free tier** của Google AI Studio (không phải giới hạn của model).

| Phương án | Công sức | Kết quả |
|---|---|---|
| **A. Bật billing Google API key (khuyến nghị)** | ~0 — không đổi code | Cùng model `gemini-3.5-flash-lite`, quota Tier 1 tăng gấp hàng trăm lần; sau đó chỉ nới pacer RPM. Chi phí theo RATES: $0.30/1M input, $2.50/1M output ≈ $0.01/câu hỏi |
| B. Giảm số call (judge 1 call) + pacer configurable | Nhỏ — sửa `generation_pacing.py` + batch ngưỡng | Vẫn free; latency ~20s; tải tối đa ~5 câu/phút ở 15 RPM |
| C. Đổi provider (Groq/Cerebras/OpenAI) | **Lớn** — client hiện là Gemini REST chuyên dụng: `RATES` whitelist, `responseSchema` Google, `countTokens` preflight (`gemini_budgeted.py:26-33,202-264`); LiteLLM chỉ dùng một phần. Cần wrapper mới + kiểm tra JSON schema + chất lượng tiếng Việt | Quota cao hơn free, inference nhanh hơn, nhưng rủi ro chất lượng tư vấn pháp lý |

Ghi chú kiến trúc phát hiện thêm:
- `RATES` (`gemini_budgeted.py:26`) là whitelist model + giá — thêm model mới phải sửa đây.
- Mỗi call Gemini thực hiện **3 round-trip HTTP** tuần tự: GET model availability + `countTokens` + `generateContent` — availability check nên cache lại để bớt ~0.5-1s/call.
- Pacer đánh slot theo **tên model** (`next_slots[model]`) — đổi model khác = slot riêng, và nên làm RPM configurable qua env bất kể chọn phương án nào.
- Override model per-stage đã có sẵn qua env: `JUDGE_GEMINI_MODEL`, `VERIFY_GEMINI_MODEL` (dùng để nâng chất lượng judge riêng khi cần).

### Kiểm chứng nhanh sau khi sửa
Chạy `uv run python tmp/repro_consult.py` (đã có sẵn, đổi prompt theo câu test) và so
`duration_ms` trong log `logs/tillegal-ai.log` (event `consultation_completed`).

---

## ✅ Issue 2 ĐÃ GIẢI QUYẾT (2026-12-25): chuyển LLM sang Viettel AI Gateway (GLM-5.3-Flash)

Chọn phương án D (không nằm trong đánh giá ban đầu): dùng gateway Viettel sẵn có
(`netmind.viettel.vn/gateway/v1`, OpenAI-compatible, model `zai-org/GLM-5.3-Flash`,
key `VIETTEL_API_KEY` — không bị quota free tier của Google).

### Kết quả đo được (cùng corpus, cùng câu hỏi)
| Chế độ | Trước (Gemini + pacer) | Sau (Viettel) |
|---|---|---|
| single_agent (BE mặc định) | ~45–60s, nhiều lần 502 | **~5–6s**, COMPLETED |
| multi_agent (verify bật) | nhiều phút (dự tính) | **~52s**, COMPLETED, 7 citations, verification COMPLETE |

### Thay đổi code
1. **`src/framework/llm/providers/viettel_adapter.py` (mới)** — `ViettelStructuredCompletion`:
   - httpx trực tiếp (KHÔNG LiteLLM — litellm bị treo vô hạn với bridge-scheduled calls
     trong process uvicorn; httpx trên cùng loop chạy 0.4–3.6s ở judge-sized input).
   - `response_format: json_schema` (guided decoding, gateway hỗ trợ) — tương đương
     `responseSchema` của Gemini; fallback về `json_object` nếu gateway 400.
   - `reasoning_effort: "low"` — GLM bật thinking mặc định (~7k reasoning tokens ở judge
     input lớn → hết budget 8192 trước khi kịp xuất JSON, `finish=length`); "low" là giá
     trị gateway chấp nhận cho 0 reasoning tokens (giá trị "none" bị bỏ qua).
   - Nhấn mạnh "trích dẫn nguyên văn" trong OUTPUT FORMAT: GLM có xu hướng diễn giải
     (`"Người dùng hỏi..."`) thay vì copy span — validator `Facts must be exact source
     spans` chặn; nhấn mạnh này đã sửa (4/4 pass).
   - Mã lỗi giữ tên `GEMINI_*` để `RETRYABLE_JUDGE_CODES` và error mapping hoạt động không đổi.
2. **`runtime_profile.py`** — nhánh `LLM_PROVIDER=viettel` (env): query/judge/summary/verify
   dùng `ViettelStructuredCompletion`; không pacing (private capacity), không budget ledger.
   Gemini path giữ nguyên làm fallback.
3. **`agents/verify/agent.py`** — guard `VERIFY_LIVE_PROVIDER_REQUIRED_NO_FIXTURE_PROOFS`
   chấp nhận thêm Viettel completion.
4. **`bootstrap.py`** — warmup theo provider đang chọn.
5. `.env` thêm: `LLM_PROVIDER=viettel`, `VIETTEL_BASE_URL`, `VIETTEL_MODEL`, `VIETTEL_API_KEY`.

### Việc còn lại (liên quan latency/chất lượng)
- ~~single_agent abstain trên câu nhãn hiệu (TT 06)~~ → **ĐÃ GIẢI QUYẾT bằng hybrid + rerank** (xem section dưới).

---

## ✅ Issue 3 ĐÃ GIẢI QUYẾT (2026-12-25): retrieval chuyển sang hybrid (BM25 + dense E5) + cross-encoder rerank

### Thay đổi
1. **`configs/app.yaml`** — `orchestrator.retrieval_mode: hybrid`, `dense_model_path: .models/multilingual-e5-small`,
   `rerank_enabled: true`, `rerank_model_path: .models/mmarco-mMiniLMv2-L12-H384-v1`, `top_k: 5 → 8`.
2. **Model local** (`.models/`, đã thêm vào `.gitignore`): copy từ HF cache
   (`intfloat/multilingual-e5-small` + `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1`, pin revision
   `1427fd65`). Local-only, không download khi chạy.
3. **`src/bootstrap.py`** — lifespan build **một** RetrievalService dùng chung với dense + rerank:
   model weights (~900MB) giữ ấm cross-request; trước đó hybrid mode tự build lại retrieval
   mỗi request → reload model từ disk mỗi lần (search 16.5s thay vì ~2s).
4. **`runtime_profile.py` + `query_search_bootstrap.py`** — pipeline tái dùng shared service
   (`create_query_search(..., retrieval=...)`) thay vì tự compose.
5. **`core/config.py`** — thêm `rerank_model_path`; lean `max_judge_retries 0 → 1` (GLM/vLLM
   thỉnh thoảng vi phạm cross-field contract ở judge output; 1 lượt retry với feedback hồi phục).
6. **`agents/query/semantic.py` + `prompts.py` (v6)** — phòng vệ: nếu GLM trả search_query
   mất hoàn toàn dấu tiếng Việt (fold) trong khi câu hỏi có dấu → fallback deterministic plan
   (`SEMANTIC_QUERY_FOLDED_FALLBACK`); prompt cấm bỏ dấu.
7. **`agents/search/agent.py`** — debug log tạm `search_subquery`/`search_evidence`
   (logger `tillegal.debug.search`) để soi evidence vào judge; xoá khi đã ổn định.

### Kết quả đo được (câu hỏi nhãn hiệu TT 06/VBHN, lean/single_agent)
| | BM25 top-5 (trước) | Hybrid + rerank top-8 (sau) |
|---|---|---|
| Kết quả | abstain "chưa đủ căn cứ", 0 citations | **COMPLETED, citation Điều 68 K1** (Tờ khai Mẫu 04 Phụ lục I) |
| Latency warm | ~5–6s | **~7.4–7.9s** (+2s dense RPC + rerank 20 cặp ~0.9s CPU) |
| Latency cold (sau restart) | ~6s | ~21s (load 2 model lần đầu; giữ ấm sau đó) |

### Bài học rút ra khi debug
- Console PowerShell hiển thị log UTF-8 bị làm hỏng (như mất dấu) — **phải đọc raw bytes**
  của log trước khi kết luận (giả thuyết "GLM bỏ dấu" từng sai vì display artifact).
- Cross-encoder ưu tiên chunk có breadcrumb chứa nguyên cụm truy vấn: với subquery do LLM
  paraphrase ("nội dung đơn đăng ký nhãn hiệu..."), Điều 73 "Thẩm định **nội dung đơn đăng ký
  nhãn hiệu**" được kéo lên trên cả Điều 68/69 (nội dung thật) → top_k=5 bỏ lỡ; top_k=8 giải quyết.
- 1194 unit tests pass.

### Việc còn lại (liên quan retrieval/chất lượng)
- Câu trả lời hiện chỉ cite Tờ khai (Điều 68 K1); có thể mở rộng để liệt kê thêm các tài liệu
  kèm theo (Điều 69) — cân nhắc judge prompt hoặc top_k>8 khi corpus lớn hơn.
- Debug log ở mục 7 cần xoá trước khi commit production.

---

## Issue 4: Query agent chặn oan câu hỏi có trích dẫn văn bản (scope nhị phân) — ĐÃ FIX (2026-12-25)

### Hiện tượng gốc
Câu 'Theo Nghị quyết 58/2026/NQ-HĐND của Hà Nội, doanh nghiệp được đánh giá hiệu quả sau hỗ trợ
theo những tiêu chí nào? Liệt kê đầy đủ.' → bị trả off_topic ('TilLegal chỉ hỗ trợ SHTT...') dù
NQ 58 có trong corpus và dense retrieval tìm đúng 3 chunk Điều 25 ở rank 1-3 (sim 0.90-0.92).

### Nguyên nhân
- GLM không biết nội dung văn bản 2026 (ngoài dữ liệu huấn luyện), đoán 'doanh nghiệp + hỗ trợ'
  là chính sách kinh tế → off_topic → short-circuit chặn toàn bộ luồng chỉ sau 1 LLM call.
- Scope nhị phân (legal_question / off_topic) ép model phải chặn khi không chắc.

### Thiết kế mới: scope 3 trạng thái
- `SemanticAnalysis.scope_confidence: certain | uncertain` (trường bắt buộc, guided decoding ép model trả).
- Prompt v8 (`query-semantic-v8-scope-confidence`): certain CHỈ khi chắc chắn tuyệt đối
  (chào hỏi/nấu ăn/lao động thuần... hoặc IP rõ ràng); uncertain khi lấn cận, không biết
  văn bản trích dẫn, không rõ lĩnh vực. Nguyên tắc: KHÔNG CHẮC THÌ KHÔNG CHẶN.
- `semantic.py`: off_topic + uncertain → vào luồng (search câu hỏi gốc) + warning nội bộ
  `SCOPE_UNCERTAIN_PROCEED` (ẩn với người dùng). off_topic + certain → từ chối như cũ.
- `multi_round.py`: early-exit `no_relevant_evidence` — chỉ áp dụng cho câu có flag uncertain:
  vòng 1 mà TẤT CẢ issues coverage=none (judge xác nhận không có evidence liên quan) → summary
  abstain trung thực ngay, không đốt refine rounds. Câu không có flag giữ nguyên hành vi
  multi-round (budget/no-progress chốt).

### Đo thực tế sau fix (corpus 5 văn bản)
| Câu hỏi | Trước | Sau |
|---|---|---|
| NQ 58 tiêu chí đánh giá | off_topic từ chối oan | COMPLETED, judge_sufficient, 3 citations Điều 25 K1-K3, ~27s |
| Quỹ đổi mới sáng tạo hỗ trợ DN | (chưa test) | COMPLETED, judge_sufficient, 4 citations, 14.6s |
| Sa thải HDLĐ 2 năm (labour) | off_topic 1.1s | off_topic 1.2s (không đổi) |
| Ly hôn chia tài sản (dân sự) | off_topic | off_topic 0.7s (không đổi) |

### Guard khác phát hiện khi debug cùng phiên
- Deterministic plan (understand()) cho câu hỏi + mệnh lệnh liệt kê ('Liệt kê đầy đủ.') tạo
  subquery rác + issues rỗng → accumulate từ chối (MULTI_ROUND_INVALID_ROUND). Đã fix:
  merge fragment mệnh lệnh (liệt kê/nêu/cho biết...) vào câu hỏi trước; issues rỗng ở nhánh
  override được map 1:1 với subqueries.

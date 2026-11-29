# Evidence tích lũy nhiều vòng - bước 5

Baseline: `9ed04aa` trên `feature/query-summary-orchestrator` (bước 4 đã kiểm tra).
Graph vẫn một lượt. Module này là boundary dữ liệu độc lập, không phải vòng lặp.

## Thiết kế và compatibility

- Tái sử dụng QueryPlan, SearchOptions, native SearchState/grouping, identity của
  adapter Judge, core Judge/Summary, renderer và public Summary schema `2`.
- Carrier vẫn là `NativeJudgeResult(adapted, judge_result, telemetry)` để consumer
  cũ không cần loại object mới. Boundary nhiều vòng nằm ở
  `adapted.native_context.schema_version = "multi-round-v1"`; nội dung là
  `{"schema_version":"multi-round-v1","aggregate":{...}}`. Aggregate cũng có
  `schema_version="multi-round-v1"`. Carrier một lượt không đổi shape/version.
- `restore_judge_carrier` dispatch theo native context, tái dựng mọi map từ native
  rounds và đối chiếu toàn bộ adapted input trước khi validate Judge output.
- Summary adapter dùng dispatcher chung. Input/public output Summary vẫn schema
  `2` vì fields claim/citation/source không thay đổi; không cần migration IDs.
- SinglePassOutput/finalize/CLI đã dùng NativeJudgeResult/asdict và adapt_judge;
  dispatcher làm chúng đọc/serialize được carrier mới. Không cần sửa graph/CLI.
- QueryRefiner cũng dùng dispatcher, với previous_plan là plan của round cuối,
  canonical issues không đổi và history bao gồm tất cả rounds. Interface refine
  ban đầu được giữ nguyên. Không thêm provider/config vào bootstrap.

## Hai lớp dữ liệu

Các Pydantic model ở `agents/evidence/accumulator.py` dùng extra=forbid/frozen.
Frozen là ở cấp model; các dict/list con vẫn có thể sửa bởi caller, nên mọi adapter
phải tái dựng/validate lại, không được tin object chỉ vì đã từng validate.

`EvidenceAggregate` gồm schema_version, request_id, canonical_plan, options,
search_rounds, issue_map, evidence_store, diagnostics.

`SearchRound` gồm round_id (1-128 ký tự có nội dung), round_index (0-15), request_id
(1-256), options và native_state. Native state giữ plan, requests, responses,
status/completeness, warnings/errors, groups/occurrences và execution counters.
Response subtypes được phục hồi trước khi serialize để giữ fusion/reranking.

`StoreEvidence` gồm evidence_id, native source payload, payload_content_sha256 và
occurrences. Native payload giữ nguyên source/document/structure/chunk IDs,
snapshot, source/chunk metadata, content và hash được nguồn cung cấp.
payload_content_sha256 là SHA256 thực tính trên UTF-8 content, không phải version ID
pháp lý. Không tự sửa hash/metadata của nguồn hoặc suy ra document version từ hash.

`StoreOccurrence` giữ round_id/index, group_index/occurrence_index, subquery_index,
response_index, query, native response request_id, rank, raw_score, score_kind,
retrieval_method, issue_indices và issue_ids. Request retrieval không có ID riêng;
request_id ở occurrence là ID của RetrievalResponse theo contract hiện có. Parent
request ID nằm trên round. Native response chứa fusion/reranking/index diagnostics
có thể tra bằng round + response_index; không flatten mất extensions.

## Trusted context và kiểm tra native

Tất cả rounds phải cùng request_id, original question, canonical issues (cả nội
dung lẫn thứ tự), ngày và toàn bộ SearchOptions. Policy v1 không cho đổi mode,
top_k, date hoặc usage policies giữa rounds. Plan chỉ được đổi subqueries và
search_objectives; mọi field ngữ cảnh/phân tích còn lại phải bằng canonical_plan.
Do đó plan từ Query refine bước 4 dùng được mà không cấp lại issue identity.

ID issue giữ công thức một lượt theo request_id + issue index + text. Không lấy
ID do model đưa vào làm chỉ số hoặc đoán liên kết bằng similarity.

Kiểm tra số request/response, query/context tương ứng, dừng ở failure đầu tiên,
execution counter theo truy vấn thực thi có cache exact-text, rồi dựng lại _finish
để đối chiếu grouping/status/warnings/occurrences. Chỉ có list rounds đã thực thi;
không đưa query mới đề xuất vào history. Như boundary một lượt, caller là nguồn
trusted về việc thực sự đã gọi Search; consistency check không xác thực chữ ký.

Order phải liên tiếp 0..N-1; round_id duy nhất. Policy duplicate ingestion là
**reject**, kể cả cùng nội dung, không âm thầm cộng occurrence hoặc bỏ qua.

## Identity, dedup và conflicts

Identity dùng đúng `_id(request_id, "E", native_payload)` hiện có, loại bốn field
query-local: rank, raw_score, score_kind, retrieval_method. Mọi metadata nguồn còn
lại tham gia payload. Cùng payload -> một evidence, bổ sung occurrences. Thứ tự
evidence trong kết quả hoặc số vòng không tham gia ID. Store serialize theo ID
được sắp xếp; occurrence giữ thứ tự round/group/occurrence thực tế.

Cùng retrieval_chunk_id khác content/snapshot/metadata giữ evidence riêng và
diagnostic EVIDENCE_IDENTITY_CONFLICT liệt kê chunk ID cùng các evidence IDs.
Không semantic dedup, không dùng title/đoạn gần giống, không chọn đè bản mới lên
bản cũ. Cùng query text hoặc native response ID ở hai round khác nhau vẫn giữ hai
occurrences. Query history dạng list duy nhất là projection để thỏa Judge schema;
mọi lần xuất hiện vẫn ở rounds/store, không mất thông tin thực thi.

## Policy FAILED/PARTIAL

Accumulator lưu nguyên rounds FAILED/PARTIAL và các evidence đã có trong store để
audit. **Adapter Judge từ chối toàn aggregate nếu có bất kỳ round không COMPLETE /
COMPLETED** bằng MULTI_ROUND_INCOMPLETE, trước khi gọi provider. Không chọn âm thầm
các round tốt, không đổi failed thành complete. Rounds clarification/not started
cũng không được đưa vào Judge. Canonical plan của aggregate phải có issues và
không đang cần clarification.

## API hàm thuần

```python
from src.applications.tillegal.agents.evidence.accumulator import (
    make_search_round, accumulate_rounds, append_round, validate_aggregate,
)

r1 = make_search_round(state1, round_id="round-1", round_index=0,
                       request_id=request_id, options=options)
archive = accumulate_rounds([r1], request_id=request_id,
                            canonical_plan=plan1, options=options)
r2 = make_search_round(state2, round_id="round-2", round_index=1,
                       request_id=request_id, options=options)
archive = append_round(archive, r2)
validated = validate_aggregate(archive.model_dump(mode="json"))
```

`make_search_round` detach/serialize state và kiểm tra cấu trúc; accumulate/validate
kiểm tra consistency/identity đầy đủ. Không hàm nào ở accumulator gọi model,
retrieval, database hoặc tự chạy agent. Schema JSON lấy từ
`EvidenceAggregate.model_json_schema()`; quan hệ giữa fields còn do Python kiểm tra.

## Judge và Summary

```python
from src.applications.tillegal.agents.judge.multiround import adapt_rounds, evaluate_rounds
from src.applications.tillegal.agents.response.adapter import adapt_judge

adapted = adapt_rounds(archive)  # pure; không gọi Judge
carrier = evaluate_rounds(archive, judge=judge_agent)  # một lần evaluate rõ ràng
summary_input = adapt_judge(carrier, draft_version=1,
                            stop_reason="offline_multiround_example")
summary = summary_agent.summarize(summary_input)
```

Judge nhận toàn bộ evidence cùng canonical issues/date, số round COMPLETE đã
kiểm tra, history từ native requests/responses, warnings scoped theo round và
conflict warning. Core Judge/labels không đổi. Native context giữ archive đầy đủ;
Judge context.links dùng chỉ số cục bộ từng round theo schema cũ. Không diễn giải
chỉ số này thành global index; muốn resolve phải dùng occurrence có round_id ở
evidence_map/store. Query associations chỉ mô tả ý định tìm, không chứng minh support.

Summary tái dựng aggregate, đối chiếu map/projection và Judge usable IDs, rồi chọn
nội dung usable từ mọi vòng. Renderer giữ mapping claim -> citation -> evidence ->
native source. Metadata thiếu vẫn null/UNKNOWN; citations vẫn CANDIDATE_UNVERIFIED.
Không tăng draft_version theo số round: bản nháp đầu vẫn version 1. No usable/empty
evidence theo fast path Judge/Summary hiện có, không gọi model không cần thiết.

## Limits và lỗi

`AccumulationLimits`: max_archive_bytes=2000000 (1024-8000000), max_rounds=16
(1-16), max_evidence=128 (1-128), max_occurrences=512 (1-512),
max_judge_input_bytes=100000 (1024-120000). Đây là giới hạn boundary, không phải
search budget của graph. Không truncate evidence/rounds/diagnostics. Cấu hình v1
ở consumers mặc định vẫn giới hạn archive 2MB; nâng limit ở một producer không tự
nới consumer. Summary còn giới hạn toàn input 2MB mặc định; Judge còn giới hạn
messages gồm system/schema, vì thế vẫn có thể trả JUDGE_INPUT_LIMIT dù projection
đạt giới hạn byte trước prompt.

AccumulationError.code: MULTI_ROUND_INVALID_LIMITS, MULTI_ROUND_INVALID_ROUND,
MULTI_ROUND_CONTEXT_MISMATCH, MULTI_ROUND_ORDER_INVALID,
MULTI_ROUND_DUPLICATE_ROUND, MULTI_ROUND_ARCHIVE_LIMIT, MULTI_ROUND_STORE_LIMIT,
MULTI_ROUND_STORE_MISMATCH, MULTI_ROUND_INCOMPLETE,
MULTI_ROUND_JUDGE_INPUT_LIMIT, MULTI_ROUND_JUDGE_SCHEMA_LIMIT.
restore_judge_carrier bọc lỗi carrier thành JUDGE_INVALID_NATIVE_CARRIER;
Summary trả SUMMARY_INVALID_NATIVE_CARRIER qua contract hiện có.
Không fabricate telemetry, không log full archive/prompt tự động.

## Ví dụ và kiểm tra offline

```powershell
python -B -m examples.evidence_multiround_offline
python -B -m pytest tests/unit/applications/tillegal/test_evidence_multiround.py -q -p no:cacheprovider
```

Ví dụ dùng native state tổng hợp: vòng 1 có A; vòng 2 có B và A với rank/score khác.
Store có 2 evidence với occurrences A=2/B=1. Judge fixture trả usable A/B; Summary
fixture sinh citation cả hai. `examples/evidence_multiround.json` là archive JSON
đầy đủ hai vòng được tạo bằng chính accumulator và được test validate lại.

Tests kiểm tra identity/conflicts/provenance/native extensions/context/partial/
tampering/limits/empty/compatibility/refine/envelope; không chứng minh chất lượng
ngữ nghĩa hoặc tính đúng pháp lý. Không live model/database. Phần dành cho bước 6:
đăng ký refine node, điều kiện tìm bổ sung, budget/deadline và stop_reason của vòng
lặp. Chưa thực hiện bất kỳ thay đổi routing hoặc số Search calls của graph.


## Kết quả kiểm tra tại bàn giao bước 5

- `python -B -m pytest tests -q -p no:cacheprovider`: 916 passed.
- Trong đó module `test_evidence_multiround.py`: 42 cases passed.
- `python -B -m ruff check --no-cache .`: pass toàn repo.
- `ruff format --check` trên 8 file Python thuộc bước 5: pass.
- Ví dụ offline: 2 rounds, 2 evidence, occurrences A=2/B=1,
  Judge SUFFICIENT, Summary DRAFT_UNVERIFIED, draft_version=1.
- Không chạy live model/database hoặc type checker. Không thay đổi graph/routing.

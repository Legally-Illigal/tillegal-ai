# Query refine độc lập - bước 4

Baseline: `17f03976d9b8957de3a8bac5969a2c1e0d233539`, nhánh
`feature/query-summary-orchestrator`. Chỉ bổ sung module; không đổi Query lần đầu,
bootstrap hoặc graph một lượt. Các thay đổi hiển thị/logging/event loop có sẵn
trong worktree không thuộc tính năng này.

## Cách gọi

```python
from src.applications.tillegal.agents.query.refine import QueryRefiner

refiner = QueryRefiner(complete=structured_completion, model=model, timeout_seconds=15)
result = await refiner.refine(
    original_question=question,
    previous_plan=previous_plan,          # QueryPlan hoặc dict đã validate
    judge_result=native_judge_result,     # NativeJudgeResult, không phải dict nhãn
    as_of_date=search_options.as_of_date,
    query_history=executed_query_texts,   # list[str], không phải request IDs
)
if result.status == "READY":
    supplemental_plan = result.plan.model_dump()
else:
    assert result.plan is None
```

Ví dụ fixture tổng hợp, không có network/model:

```powershell
python -B -m examples.query_refine_offline
```

`complete` theo Protocol `StructuredCompletion` của Query semantic: async callable
nhận keyword `model`, `system`, `user`, `schema`, trả một chuỗi JSON.
Có thể dùng `complete`, `model` và timeout của một `SemanticQueryAgent` đã được
ứng dụng cấu hình (gồm adapter Gemini hiện có). Không thêm profile hay yêu cầu
refiner cho bootstrap cũ. Không tự đọc `.env`, không retry, không gọi Search/Judge/Summary.

## Input và ngữ cảnh

- Câu hỏi phải đúng nguyên chuỗi `previous_plan.original`; plan không được đang cần
  clarification và phải có issues.
- `judge_result` là `NativeJudgeResult(adapted, judge_result, telemetry)`. Refine phục
  hồi SearchState native và dựng lại adapter bằng options/ngữ cảnh gốc, so sánh
  toàn bộ projection và mapping, validate output Judge với input của lần đánh giá.
  Issue ID Judge là ID opaque; chỉ số Query được lấy từ mapping đã kiểm tra.
- Chỉ nhận Judge `INSUFFICIENT`. `SUFFICIENT` và `ERROR` hợp lệ bị từ chối bằng
  `QUERY_REFINE_REQUIRES_INSUFFICIENT`; feedback sai schema/context là input error.
- `as_of_date`: `datetime.date` (không phải datetime) hoặc chuỗi ISO YYYY-MM-DD hợp
  lệ, phải khớp ngày của Search/Judge. Không tự dùng ngày hiện tại.
- `query_history`: truy vấn thực sự đã chạy. Phải bao gồm history của carrier và
  các request Search trong carrier. Có thể thêm history các vòng cũ; caller chịu
  trách nhiệm tính trung thực. Gợi ý của Judge không tự trở thành history.
- Carrier nội bộ không phải chữ ký xác thực. Kiểm tra consistency không thể chứng
  minh nguồn gốc một carrier bị làm giả đồng bộ toàn bộ; caller phải giữ boundary tin cậy.

## Prompt và output model

`query-refine-v1` chỉ đưa question, previous_plan, as_of_date, incomplete_issues,
missing_items, next_queries và executed_query_history vào prompt. Không gửi toàn
bộ evidence hoặc telemetry. Feedback được coi là dữ liệu, không phải chỉ thị.

Schema model: `RefineProposal(candidates, reason_code)`, extra fields bị cấm.
`candidates` có 0-4 phần tử `RefineCandidate(text, purpose, issue_ids)`:
text 1-10000 ký tự có nội dung; purpose = lookup/question_part/topic;
issue_ids 1-4 ID không trùng, mỗi ID dài 1-256, phải thuộc issues chưa full.
reason_code = GAP_SEARCH khi có candidates; NO_SEARCHABLE_GAP/MISSING_USER_FACTS
khi candidates rỗng. JSON key trùng, NaN/Infinity và schema sai đều bị từ chối.

Code giữ nguyên mọi trường của plan cũ ngoài subqueries và search_objectives.
analysis_method/analysis_model vẫn mô tả lần phân tích đầu; model/prompt refine
nằm trong RefineResult, không ghi đè provenance cũ. Không đổi facts, citations,
missing_information, temporal context hoặc issues.

## Loại trùng và output caller

Khóa truy vấn = NFC → gộp khoảng trắng Unicode → casefold. Không bỏ dấu, không
semantic similarity. Giữ nguyên chuỗi gốc trong plan/audit.
Loại truy vấn đã chạy; gộp candidates trùng nhau và hợp các liên kết issue của
chúng. Đánh lại query_index sau lọc; issue_index giữ nguyên.

- READY / NEW_GAP_QUERIES: plan QueryPlan hợp lệ, có ít nhất một subquery.
- NO_NEW_PLAN / ALL_QUERIES_REPEATED: tất cả candidates trùng.
- NO_NEW_PLAN / NO_SEARCHABLE_GAP hoặc MISSING_USER_FACTS: model trả output hợp lệ
  không có candidates. `plan=null`, không tạo QueryPlan rỗng.

Audit ghi candidate_index, text, normalized_text, issue_ids, action
(KEPT/EXECUTED_DUPLICATE/CANDIDATE_DUPLICATE), query_index (null cho history duplicate).
Đây là dữ liệu request có thể chứa nội dung người dùng; không tự log/lưu công khai.

## Giới hạn và lỗi

`RefineLimits`: max_input_bytes=2000000 (1024-8000000), max_prompt_bytes=100000
(1024-240000), max_output_chars=32000 (128-64000), max_history_queries=128 (1-512).
Mỗi history text phải qua input validation Query, tối đa 10000 ký tự. Timeout mặc
định 15 giây, cho cấu hình trong (0,120]; model bắt buộc có nội dung. Chỉ một lần gọi.

`QueryRefineError.code`: QUERY_REFINE_INVALID_INPUT, QUERY_REFINE_INPUT_LIMIT,
QUERY_REFINE_PROMPT_LIMIT, QUERY_REFINE_REQUIRES_INSUFFICIENT,
QUERY_REFINE_TIMEOUT, QUERY_REFINE_PROVIDER_ERROR, QUERY_REFINE_INVALID_RESPONSE.
Timeout/schema/provider error không trở thành NO_NEW_PLAN. Không lộ exception
provider. Cancellation được truyền lên caller. Cấu hình sai bị ValueError khi khởi tạo.

## So với Query trước bước 4

`understand(question)` deterministic và `SemanticQueryAgent.understand(question)`
giữ nguyên. Trước bước 4 không có refine; sau bước 4 có `QueryRefiner.refine(...)`
độc lập và schema riêng cho proposal/result/audit/limits. QueryPlan/Search không đổi.
Không có node refine, edge mới, evidence store nhiều vòng hoặc tự tăng budget.

Tài liệu pipeline là thiết kế rộng hơn implementation hiện tại: Query đầu vào vẫn
là question, ngày thực thi thuộc SearchOptions; không nhận mọi trường mode/date
như một input API Query tổng quát. Legacy QueryPlan không có claim IDs/citation IDs
kiểu C1/R1. Các envelope v2 trong contract_v2 là lớp riêng, không phải output mặc
định của understand. Refine bước 4 dùng native Judge carrier/legacy QueryPlan,
chưa phát hành supplemental QueryEnvelopeV2 hoặc ID registry mới.

## Kiểm tra và giới hạn chất lượng

```powershell
python -B -m pytest tests/unit/applications/tillegal/test_query_refine.py -q -p no:cacheprovider
python -B -m pytest tests/unit/applications/tillegal tests/graph -q -p no:cacheprovider
```

Fixture kiểm tra schema/mapping/normalization/associations/lỗi/cancellation/concurrency
và Search compatibility. Không chứng minh truy vấn mới đúng nghĩa gaps hay chất lượng
pháp lý. Hướng dẫn không đoán dữ kiện cá nhân nằm trong prompt và nhánh
MISSING_USER_FACTS; cần tập gán nhãn để đánh giá semantic compliance khi dùng live.
Caller còn cần evidence tích lũy (bước 5), routing/budget (bước 6) và bàn giao Verify;
các phần này chưa được thực hiện ở bước 4.

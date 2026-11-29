# Orchestrator hỏi đáp nhiều vòng - bước 6

Baseline `57976fc` (evidence nhiều vòng), sau `9ed04aa` (Query refine).
Nhánh `feature/query-summary-orchestrator`. Bước này thêm graph/CLI riêng;
`SinglePassWorkflow`, `create_single_pass_workflow` và `scripts.run_orchestrator`
vẫn giữ nguyên. Không triển khai Verify/Faith-Search hoặc toàn bộ bàn giao bước 7.

## Graph thực tế

```text
START -> Query -> Search -> Accumulate -> Judge
           |                    |           |
           | clarification      | failed/   +-- SUFFICIENT -> Summary -> Finalize -> END
           | hoặc query error   | partial   |
           +-> Finalize         +-> Finalize+-- INSUFFICIENT
                                            |   +-- hết round budget -> Summary
                                            |   +-- đủ ngưỡng no-progress -> Summary
                                            |   +-- còn lượt -> Refine
                                            |                  +-- READY -> Search
                                            |                  +-- NO_NEW_PLAN -> Summary
                                            |                  +-- lỗi -> Finalize ERROR
                                            +-- ERROR
                                                +-- technical allowlist + budget -> Retry wait -> Judge
                                                +-- còn lại -> Finalize ERROR
```

Accumulator còn có nhánh lỗi riêng `accumulation_error`. Summary lỗi kết thúc
`summary_error`. Nhãn Judge và trạng thái workflow độc lập; timeout/cancellation
propagate theo GraphExecutor/lifecycle, không dựng envelope hoàn thành giả.

## Contracts và state

- `MultiRoundState` mở rộng state hiện có, giữ `question` là input gốc, `plan` là
  kế hoạch hiện hành, `canonical_plan` là kế hoạch vòng đầu. Giữ request_id/run_id,
  trusted SearchOptions/as_of_date của pipeline; model không ghi budget/counter.
- `rounds` chứa từng SearchRound native; `aggregate` là EvidenceAggregate bước 5,
  schema `multi-round-v1`. Evidence IDs, canonical issues/mapping, provenance,
  occurrences/conflicts đều dùng accumulator/adapters đã có, không tự dedup lại.
- `judge_carrier` chứa input/evidence snapshot đã validate cùng result/telemetry
  mới nhất. History từ actual requests/responses trong aggregate. Refine nhận
  plan vòng cuối, feedback Judge mới nhất, câu hỏi gốc và history thực tế.
- Không tính proposal thành truy vấn đã chạy. Chỉ sau Search trả outcome mới
  tạo round và tăng counter. Nếu Search bị hủy trước outcome, chỉ có audit started/
  interrupted, không tạo SearchState COMPLETE giả.
- Node trả updates mới; payload vào refiner/worker/provider được tách bằng copy.
  Request khác nhau có state/counters/deadline/snapshots riêng. Injected services
  và providers dùng chung phải hỗ trợ concurrency như contract một lượt.

Output mới `MultiRoundOutput.schema_version="multi-round-workflow-v1"` giữ các
trường trạng thái/answer của output một lượt và thêm counters, budgets,
search_rounds, evidence_archive, events. Summary/public citation schema vẫn `2`;
bản nháp đầu luôn version 1, verification_status=NOT_RUN.

Output validator phục hồi carrier và archive từ native data, kiểm tra context,
round counter, budget và liên kết Summary-source. Không dựng một Summary request
mới chỉ để validate carrier (request Summary có byte budget riêng).

Nếu Search vòng sau FAILED/PARTIAL, output là ERROR/search_failed, không gọi Judge
hoặc Summary từ partial. Archive vẫn lưu round lỗi đúng policy bước 5. Carrier
Judge trước đó có thể được giữ để audit, nhưng số rounds trong input carrier thể
hiện rõ nó chưa đánh giá round lỗi; không hiển thị kết quả cũ thành success.
Nếu accumulation vượt limit, raw rounds vẫn nằm trong search_rounds, archive chỉ
là prefix hợp lệ trước lỗi; không bỏ evidence cũ hoặc giả aggregate hợp lệ.

## Config và định nghĩa counters

`MultiRoundConfig` là Pydantic extra=forbid/frozen, không nhận bool làm số vòng:

| Trường | Mặc định | Giới hạn |
|---|---:|---|
| max_search_rounds | 3 | strict int 1-16 |
| max_judge_retries | 1 | strict int 0-3, tổng toàn request |
| max_summary_retries | 1 | strict int 0-3, tổng toàn request |
| no_progress_patience | 2 | strict int 1-16 |
| retry_backoff_seconds | 0.1 | finite float 0-10 |

- **Round**: một lần gọi Search agent cho một plan, có thể chứa nhiều subquery.
  Mặc định 3 rounds = 1 lượt đầu + tối đa 2 lượt bổ sung.
- **Subquery / retrieval call**: Search có thể chạy nhiều requests, và cache truy
  vấn trùng chính xác trong cùng round. Không lấy số calls này làm round count.
- `search_rounds_completed`: số lần Search trả outcome, gồm FAILED/PARTIAL.
- `judge_attempts`: số lần core Judge.evaluate trả kết quả, initial + retries;
  empty-evidence fast path cũng là attempt nhưng telemetry.provider_calls=0.
- `judge_retries`: retry kỹ thuật đã đi qua backoff; tách khỏi initial attempts,
  không tăng rounds và không gọi Search lại.
- `refine_calls`: số lần refiner trả result hoặc lỗi contract đã phân loại.
- `no_progress_streak`: số vòng liên tiếp không có cải thiện cấu trúc sau baseline.

Attempt bị hủy khi đang chạy chưa có completed counter; audit có started/interrupted.
Không ghi fake provider call/token/cost. Telemetry của agents và duration đo thực
được giữ ở events. Recursion limit = `8 + 6*max_search_rounds + 2*max_judge_retries`,
là hàng rào kỹ thuật phụ, đã kiểm tra với budget 16 rounds; nghiệp vụ vẫn dùng counters.

## Retry policy

Allowlist chính xác: `GEMINI_RATE_LIMITED`, `GEMINI_SERVICE_UNAVAILABLE`.
Ngoài code, telemetry core Judge phải ghi stage=provider và provider_calls=1.
Nhờ vậy model tự trả ERROR với một code giống allowlist không được kích hoạt retry.
Core Judge phải đã trả kết quả từ worker trước khi tạo retry. Input/evidence cùng
snapshot được tái dựng xác định từ archive; retry không sửa prompt/input để chữa lỗi.

Không retry `PROVIDER_TIMEOUT`, `PROVIDER_ERROR` không phân loại, auth/permission,
schema/reference/context/input-limit hoặc lỗi nội bộ. Không thêm retry ngầm vào
Query/Search; Summary có retry tường minh theo max_summary_retries, cùng allowlist/provider-stage và deadline; GeminiStructuredCompletion hiện có num_retries=0. Backoff là
async sleep có thể hủy, giới hạn bởi remaining deadline, không reset deadline.

Không retry timeout của sync provider: hủy await thread không chứng minh HTTP/SDK
đã dừng. Nếu workflow timeout/cancel thì không sinh nhánh/attempt mới. Budget retry
là tổng toàn request, không reset ở round tiếp theo. Diagnostic lỗi retry được giữ
trong events; lỗi đã phục hồi không bị đưa vào final errors như một lỗi hiện hành.

## No-progress policy

Chỉ so sánh sau accumulate hợp lệ và Judge trả SUFFICIENT/INSUFFICIENT. Baseline
đầu không tính là stagnant. Các tín hiệu được ghi rõ trong event `progress`:

1. Có evidence payload ID mới.
2. Có cặp (evidence_id, issue_id) mới trong native associations. Một occurrence
   lặp/rank-score khác không tự là association mới; association không đồng nghĩa support.
3. Coverage của ít nhất một canonical issue tăng theo none < partial < full.
4. Tập missing_items chuẩn hóa NFC/whitespace/casefold giảm thành strict subset.

Bất kỳ tín hiệu nào cũng reset streak; explanation đổi hoặc đảo thứ tự gaps không
phải tiến triển. Cùng evidence ID vẫn có thể hữu ích vì có association/coverage mới.
Một round không có payload mới không tự buộc dừng. Khi liên tiếp đạt ngưỡng cấu
hình, policy bảo thủ dừng: không dùng thêm lượt để thử query khác sau nhiều round
không cải thiện một trong các tín hiệu này. Không khẳng định mọi query khác đều vô ích.

Thứ tự quyết định: SUFFICIENT trước, rồi hard search budget, rồi no_progress, rồi
Refine. Refine NO_NEW_PLAN (gồm chỉ còn truy vấn lặp hoặc cần dữ kiện cá nhân) cho
stop_reason=no_new_query; lỗi refine giữ refine_error, không giả NO_NEW_PLAN.

## Stop reasons và output đọc

`judge_sufficient`, `search_budget_exhausted`, `no_new_query`, `no_progress`,
`search_failed`, `judge_error`, `refine_error`, `summary_error`,
`clarification_required`, `query_error`, `accumulation_error`.

Hết budget/no-progress giữ Judge INSUFFICIENT, truyền đúng stop_reason/gaps sang
Summary để chỉ viết phần usable hoặc abstain. Renderer/display_response có các
limitations. Không gán VERIFIED; request COMPLETED chỉ là workflow đã xong.
Clarification ở Query đi thẳng Finalize, không Search để đoán dữ kiện cá nhân.

## Deadline, cancellation và Gemini owner loop

Một monotonic deadline được đặt khi execute, không reset giữa nodes/rounds/retries.
GraphExecutor quản lý timeout/lifecycle/cancellation; guards kiểm tra token/deadline
trước khi bắt đầu và sau khi nhận kết quả. Search nhận per-query timeout không vượt
remaining time. Query/refine async chạy trên owner loop và bị cancellation của
invocation ngắt; interface understand/refine không có per-call timeout argument.

Judge/Summary sync chạy bằng asyncio.to_thread, giữ detached request/telemetry.
CLI live dùng OwnerLoopProvider mới nhận loop=asyncio.get_running_loop() và async
GeminiStructuredCompletion hiện có; bridge đưa SDK coroutine về loop đó. Bridge nằm
trong file riêng để commit không phụ thuộc sửa đổi event-loop chưa commit của người dùng. Không asyncio.run riêng ở mỗi worker/vòng.

Giới hạn còn lại: các transport sync đang có timeout I/O riêng (Gemini 90s, worker
wait 95s), không nhận remaining deadline per call. Workflow ngừng chờ theo deadline
nhưng thread/SDK có thể còn chạy đến I/O timeout. Kết quả muộn không cập nhật state,
không retry chồng. Python process shutdown có thể phải đợi thread; deadline bảo đảm
thời gian chờ workflow, không phải bằng chứng request ngoài đã bị hủy. Không sửa
transport/event-loop code đang có của người dùng; helper wire_schema đã có trong
bản committed được tái sử dụng. CLI mới cũng không phụ thuộc display_result chưa commit.

## Python API

```python
from src.multi_round_bootstrap import create_multi_round_workflow
from src.applications.tillegal.agents.query.refine import QueryRefiner
from src.framework.runtime.execution_context import ExecutionContext

workflow = create_multi_round_workflow(
    pipeline,
    judge_provider=judge_provider,
    summary_provider=summary_provider,
    refiner=QueryRefiner(query_agent.complete, query_agent.model,
                         timeout_seconds=query_agent.timeout_seconds),
    config={"max_search_rounds": 3, "max_judge_retries": 1},
    allow_live=True,  # chỉ khi caller chủ động cấu hình services/provider live
)
result = await workflow.execute(question, ExecutionContext(run_id=run_id, request_id=request_id),
                                timeout_seconds=240)
```

Provider mock phải khai báo mode="mock" để không cần allow_live; services/refiner
do caller inject rõ ràng, bootstrap không tự tạo network client hoặc đọc .env.
Entrypoint một lượt không đổi và không tự bật loop theo config mới.

## CLI và fixture

Ví dụ đi qua graph thật, ít nhất 2 rounds, không network/model:

```powershell
python -B -m examples.orchestrator_multiround_offline
python -B -m scripts.run_multiround --max-search-rounds 3
```

CLI mới mặc định fixture với câu hỏi synthetic cố định, không cần key và không
đọc .env. CLI cũ vẫn một lượt. Bật live rõ ràng (chỉ là hướng dẫn, chưa chạy live):

```powershell
python -B -m scripts.run_multiround --allow-live `
  --question "Câu hỏi pháp luật của bạn" --as-of-date 2026-11-29 `
  --max-search-rounds 3 --max-judge-retries 1 --timeout-seconds 240
```

Live dùng Query semantic Gemini/refine, Judge/Summary Gemini owner loop và Search
BM25 top_k=3, policy EXPERIMENTAL_ONLY, cùng cơ chế cấu hình đã có. API key chỉ đọc
khi live opt-in; không in key/config/header hoặc raw exception. Fixture không cho
thay câu hỏi synthetic bằng câu hỏi thật. --output-root chọn thư mục artifacts;
mặc định tmp/multiround-runs/<run-id>, không thuộc commit.

## Audit/log

Mỗi node emits started/finished hoặc failed/interrupted. Có request/run ID,
round ID/index, Judge attempt/attempt_id riêng, input/output, duration thực đo và
retry/progress diagnostics. CLI lưu mỗi event thành JSON có sequence không trùng,
không ghi đè round trước; output.json giữ envelope/audit/counters cuối và display.txt
giữ bản đọc. Interrupted runs có failure.json chứa safe code, không thành công giả.

API có thể inject async audit_sink để giữ audit khi timeout/cancel không có final
output. Không có sink thì events chỉ nằm trong output thành công/lỗi đã finalize;
exception ngắt workflow không trả state snapshot giả. Full prompts/source có thể
chứa dữ liệu người dùng; artifacts là output riêng của lần chạy, không log ra console
mặc định, không commit artifacts và không tự đẩy chúng lên dịch vụ ngoài.

## Kiểm tra và giới hạn chất lượng

Tests offline xác nhận số calls/payload thực, ID/provenance, budgets, no-progress,
retry allowlist, failed/partial, deadline, cancellation ở từng stage/backoff,
late thread result, concurrency, CLI artifacts và compatibility đường một lượt.
Không gọi model/database live; fixture không chứng minh chất lượng pháp lý hoặc
refine thực tế. Chưa có Verify/Faith-Search, persistent evidence store/checkpointer
cho resume hoặc chính sách hậu kiểm/sửa draft.


## Kết quả kiểm tra bàn giao

- Kiểm tra trọng yếu bước 4-5/loop bridge trước nối graph: 80 passed.
- `python -B -m pytest tests -q -p no:cacheprovider`: 973 passed trên working tree.
- Snapshot chỉ chứa code committed baseline và file Python mới: 972 passed toàn bộ;
  bộ graph/CLI cuối cùng 57 passed. Xác nhận CLI/bridge không phụ thuộc thay đổi
  hiển thị/event-loop chưa commit của người dùng.
- `ruff check --no-cache .`: pass toàn repo; format check 7 file Python mới: pass.
- Ví dụ entrypoint graph thật: 2 rounds, 1 refine, 2 Judge attempts, 2 citations,
  stop_reason=judge_sufficient, Summary DRAFT_UNVERIFIED, verification_status=NOT_RUN.
- Không gọi model/database live; không đọc nội dung .env hoặc secret khi kiểm tra.
- Chưa chạy type checker hoặc đánh giá chất lượng pháp lý/live. Không thực hiện
  toàn bộ bước 7; kiểm tra ở đây thuộc acceptance/regression cần cho bước 6.


## Sửa lỗi Summary HTTP 503

Summary hiện có max_summary_retries mặc định 1, cấu hình CLI --max-summary-retries
(0-3). Chỉ retry lỗi provider đã phân loại GEMINI_SERVICE_UNAVAILABLE/GEMINI_RATE_LIMITED,
không retry schema/auth/timeout. Retry cùng input/draft version, không chạy lại
Query/Search/Judge. summary_attempts/summary_retries và attempt IDs nằm trong audit.
Retry hữu hạn là mitigation theo hướng dẫn Google, không chứng minh nguyên nhân
HTTP 503 hoặc bảo đảm provider sẽ thành công.

Có thể thử lại CHỈ Summary từ run đã có Judge hợp lệ, giữ nguyên file nguồn:

```powershell
python -B -m scripts.retry_summary --from-run tmp/multiround-runs/<run-id> --check-only
python -B -m scripts.retry_summary --from-run tmp/multiround-runs/<run-id> --allow-live
```

Lệnh replay live gọi một lần Summary, không gọi database/Search/Query/Judge;
--check-only không đọc .env, không gọi API. --model tùy chọn override rõ ràng.
Output mới nằm trong tmp/summary-replays. Chưa kiểm chứng live trong bản sửa này.
Nguồn: https://ai.google.dev/gemini-api/docs/troubleshooting (retry strategy).

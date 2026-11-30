# Context hội thoại tuyến tính trước Orchestrator

## Phạm vi và baseline

- Baseline: `b51e0f4d5814e986bbb4408dca0faa0e3e3a57b2`, nguồn
  `feature/query-summary-orchestrator`.
- Nhánh triển khai: `feature/conversation-context`.
- Baseline đã có graph nhiều vòng, Query refine, evidence tích lũy, Verify và
  recovery. Chưa có entrypoint nhận lịch sử để dựng câu hỏi canonical.
- Working tree ban đầu có sửa `scripts/run_multiround.py` (default top-k 3 → 10)
  và `tmp/` chưa track. Không đưa các phần này vào commit context.
- Chỉ thêm module Python, tests, ví dụ và tài liệu; không sửa agent/core graph,
  HTTP API, BE, FE hoặc provider lifecycle hiện có.

## Luồng thực tế

```text
ConversationService.execute(prompt, context, history=...)
  → validate + snapshot input
  → GraphExecutor (deadline/lifecycle/cancellation chung)
      → history rỗng: bypass, không có provider attempt
      → có history: ContextResolver → validate output
          ├─ CLARIFICATION_REQUIRED → trả câu hỏi làm rõ, không gọi graph pháp lý
          └─ READY → workflow.execute(resolved_question, context, remaining_time)
                       → Query → Search → Accumulate → Judge
                       → refine/Search theo budgets hiện có
                       → Summary → Verify/recovery nếu workflow đã cấu hình
                       → Finalize
```

Đây là application preparation step do executor quản lý, không phải bản sao
routing pháp lý và chưa phải node mới trong graph LangGraph bên trong.
Workflow được inject vẫn quyết định có Verify/recovery hay không. Service không
tự bật hoặc tắt Verify. Entry points Python/CLI cũ hoàn toàn không đổi.

`resolved_question` là câu hỏi canonical gửi vào workflow. QueryPlan, refine,
carrier và report binding dùng ngữ cảnh đó. `user_prompt` giữ nguyên ở envelope
hội thoại, không ghi thêm vào bound Summary/Verify report. Envelope kiểm tra
câu hỏi carrier Judge khớp resolution khi carrier tồn tại.

## Files và API Python

| File | Trách nhiệm |
|---|---|
| `src/applications/tillegal/conversation.py` | Schemas, limits, resolver async, application service và envelope |
| `tests/graph/test_conversation_context.py` | Contract và integration offline với graph thực |
| `examples/conversation_context_offline.py` | Hai lượt dùng service thật, QA/Verify fixture |
| `docs/conversation_context.md` | Contract, vận hành, kiểm thử và giới hạn |

API chính:

```python
from src.applications.tillegal.conversation import ContextResolver, ConversationService
from src.framework.runtime.execution_context import ExecutionContext

# workflow là MultiRoundWorkflow đã được composition root hiện có cấu hình.
# complete là StructuredCompletion async được inject, không phải CLI function.
resolver = ContextResolver(complete=complete, model=model_name, timeout_seconds=15)
service = ConversationService(workflow, resolver=resolver)
result = await service.execute(
    "Vậy có được xây nhà không?",
    ExecutionContext(run_id="turn-2", request_id="request-2"),
    history=[{"role": "user", "content":
              "Nhà tôi ở Cần Thơ, gần sông đã được cảnh báo sạt lở."}],
    timeout_seconds=120,
)
```

Đoạn trên minh họa composition, không phải chương trình tự chạy: `workflow`,
`complete`, `model_name` do caller cấu hình. Ví dụ offline bên dưới chạy được
nguyên vẹn và không yêu cầu key. Gọi không có history:

```python
service = ConversationService(workflow)
result = await service.execute(question, execution_context)
```

Không history thì không cần resolver. Có history mà không có resolver:
`CONTEXT_RESOLVER_NOT_CONFIGURED`, không bỏ history âm thầm.

## Input và limits

`ConversationRequest`:

| Trường | Kiểu/required/default |
|---|---|
| prompt | string required, không trắng, 1..10000 ký tự, giữ nguyên |
| history | list, optional default `[]`, tối đa cứng 100 turns |
| history[].role | required enum `user` / `assistant` |
| history[].content | string required, không trắng, 1..10000 ký tự |

Thứ tự list là cũ → mới, do caller cung cấp. Không suy đoán timestamp, không
đòi message IDs và không tự sắp xếp. Không nhận system/developer/tool role hoặc
extra fields; không ép số thành string. Service nhận `history=None` như bỏ qua
tham số; schema `ConversationRequest` không nhận JSON `history:null`.

`ContextLimits` đều là strict integer, không nhận bool/string, extra fields bị từ chối:

| Trường | Default | Khoảng cấu hình |
|---|---:|---:|
| max_turns | 20 | 1..100 |
| max_turn_chars | 10000 | 1..10000 |
| max_history_chars | 40000 | 1..200000 |
| max_prompt_chars | 10000 | 1..10000 |
| max_resolved_chars | 10000 | 1..10000 |
| max_input_bytes | 200000 | 128..1000000 |
| max_output_chars | 20000 | 128..100000 |

`max_history_chars` là tổng content các turn. `max_input_bytes` đo UTF-8 của
request JSON (gồm role/content/prompt); không phải token budget chính xác.
Giới hạn runtime không vượt schema cứng. Không truncate. Input vượt giới hạn
trả lỗi. Prompt bypass cũng phải vừa giới hạn resolved_question.
Nếu service và resolver nhận limits riêng, chúng phải bằng nhau.

Không tự thêm prompt vào history. Turn có text trùng prompt vẫn giữ nguyên:
text bằng nhau không chứng minh cùng một message. Bước BE sau phải phân biệt
tin nhắn hiện tại và lịch sử dựa trên identity, không dựa text.

## Output schemas

Các field dưới đây là contract context đầy đủ; nested `workflow_output` giữ
schema graph hiện có, không chép lại toàn bộ ở tài liệu này. Có thể xem schema
máy đọc bằng `.model_json_schema()` của các model.

`ContextProposal` — tất cả required, extra fields bị từ chối:

| Trường | Kiểu/quy tắc |
|---|---|
| status | `READY` hoặc `CLARIFICATION_REQUIRED` |
| resolved_question | string tối đa 10000 hoặc null; READY bắt buộc không trắng |
| clarification | string tối đa 2000 hoặc null; clarification bắt buộc không trắng |
| history_used | strict bool, phải bằng bool(used_history_turns) |
| used_history_turns | list tối đa 100 strict integers, duy nhất, 0-based trong input |
| reason_code | `NO_HISTORY`, `STANDALONE`, `CONTEXT_RESOLVED`, `AMBIGUOUS_REFERENCE` |

READY chỉ có resolved_question, clarification=null. Khi không dùng history,
resolved_question phải bằng prompt chính xác. `NO_HISTORY` chỉ do code bypass
tạo, provider không được tự khai. `CONTEXT_RESOLVED` yêu cầu có turn được dùng.
Clarification chỉ có clarification, resolved_question=null và reason
`AMBIGUOUS_REFERENCE`; history_used phản ánh turn đã dùng để nhận ra mơ hồ.

`ContextResult` mở rộng proposal bằng:
- schema_version: default/literal `conversation-context-v1`.
- user_prompt: string required, từ input trusted code, không lấy từ model.
- provider_attempts: required integer 0..1; bypass=0, có gọi resolver=1.

`ConversationOutput` — schema version riêng, không thay envelope cũ:
- schema_version: default/literal `conversation-workflow-v1`.
- request_id, run_id: required strings không rỗng, lấy từ ExecutionContext.
- resolution: required ContextResult.
- workflow_status: required `COMPLETED` / `CLARIFICATION_REQUIRED` / `ERROR`.
- workflow_output: required MultiRoundOutput hoặc null.
- trace: required list strings, context stage rồi trace của graph bên trong;
  clarification có `clarification_required` và không có graph output.

Khi READY, trạng thái wrapper khớp output graph, không tự nâng verification.
Khi clarification, workflow_output=null. Request/run IDs phải khớp nested output.
Nếu context không có request_id, service sinh một ID duy nhất trước resolve và
truyền cùng ID vào workflow. as_of_date và SearchOptions vẫn do workflow/caller
trusted cung cấp, không nằm trong output model resolver.

Ví dụ input đầy đủ:

```json
{
  "prompt": "Vậy có được xây nhà không?",
  "history": [
    {"role":"user","content":"Nhà tôi ở Cần Thơ, gần sông đã được cảnh báo sạt lở."}
  ]
}
```

Ví dụ ContextResult hợp lệ (chỉ kết quả resolve, không phải toàn workflow):

```json
{
  "status":"READY",
  "resolved_question":"Nhà tôi ở Cần Thơ, gần sông đã được cảnh báo sạt lở. Có được xây nhà tại đó không?",
  "clarification":null,
  "history_used":true,
  "used_history_turns":[0],
  "reason_code":"CONTEXT_RESOLVED",
  "schema_version":"conversation-context-v1",
  "user_prompt":"Vậy có được xây nhà không?",
  "provider_attempts":1
}
```

## Trust boundary và lỗi

History/prompt là dữ liệu chưa tin cậy, serialized trong user payload, tách
system policy. Prompt resolver yêu cầu ưu tiên dữ kiện người dùng sửa ở lượt
mới; không thực hiện tool, thay budget hay thêm sự kiện/ngày/điều kiện pháp lý.
Assistant turn chỉ dùng hiểu tham chiếu, không phải fact đã xác nhận hoặc
evidence. Không chuyển history sang evidence_store hoặc semantic Verify.

Schema kiểm tra cấu trúc, references, limits và trạng thái, không chứng minh
model luôn giữ đúng nghĩa. `history_used` và turn selection là khai báo model
được kiểm tra tính hợp lệ, chưa phải chứng minh attribution ngữ nghĩa độc lập.
Các tests semantic scenarios dùng fake output chỉ chứng minh plumbing/policy
contract; cần đánh giá model live riêng cho hallucination, injection và sửa
dữ kiện. Không tuyên bố fixture chứng minh chất lượng pháp lý.

Errors content-free được raise qua `ContextResolutionError.code`:
- CONTEXT_INPUT_INVALID: input/schema/limit sai; chưa gọi provider.
- CONTEXT_RESOLVER_NOT_CONFIGURED: có history nhưng thiếu resolver.
- CONTEXT_PROVIDER_TIMEOUT: timeout ở attempt resolver.
- CONTEXT_PROVIDER_ERROR: lỗi provider khác; không log raw exception.
- CONTEXT_OUTPUT_INVALID: JSON/schema/reference/limit/coherence sai.

Không đổi lỗi thành clarification/READY. Không fallback sang câu hỏi độc lập.
Không retry context provider. Timeout/cancel toàn workflow propagate theo
GraphExecutor, không dựng envelope thành công. Lifecycle nếu caller cung cấp
ghi failure bằng error code an toàn; không có ConversationOutput khi resolve lỗi.
Trace thành công phân biệt `resolve_context` và `resolve_context_bypassed`;
clarification có trace riêng. Caller chịu trách nhiệm lưu diagnostics lỗi theo
contract exception khi chưa có output. Không có raw-history logging mặc định.

## Provider, deadline và cancellation

Tái sử dụng `StructuredCompletion` từ Query semantic: async callable nhận
model/system/user/schema, trả JSON string. Đồng bộ bị từ chối tại cấu hình,
không chuyển owner-loop client sang thread hoặc chạy asyncio.run trong node.
Có thể inject `GeminiStructuredCompletion` hiện có từ composition async của
application; không đọc môi trường hoặc tạo provider trong module này.
Model name theo adapter hiện có (Gemini adapter tự thêm `gemini/`). Provider
SDK/network cancellation vẫn phụ thuộc adapter, không bảo đảm remote request
dừng ngay khi await bị hủy. Không khởi tạo retry chồng request.

Executor ngoài giữ timeout tổng. Resolver có timeout riêng default 15 giây,
nhưng vẫn chịu timeout tổng. Graph bên trong chỉ được nhận remaining_time;
Search/retry/recovery budgets không đổi. Deadline nội bộ graph được tính từ
remaining time; executor ngoài là chặn cuối độc lập, không cấp thêm timeout
ban đầu cho graph. Check cancellation trước resolve và trước workflow mới.
Kết quả muộn sau cancellation không tạo Query/Search tiếp theo.

Context result chỉ ghi provider_attempts thực tế 0/1, không tạo token/latency
telemetry giả. Chưa có logs history mặc định; nếu application lưu output thì
phải áp dụng chính sách dữ liệu cá nhân cho user_prompt/resolved_question.
Service không có conversation store hoặc state/ledger mutable dùng chung.

## Chạy offline và checks

Tại worktree, PowerShell:

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -X utf8 -B -m examples.conversation_context_offline
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m pytest tests/graph/test_conversation_context.py -q -p no:cacheprovider
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m ruff check --no-cache src/applications/tillegal/conversation.py tests/graph/test_conversation_context.py examples/conversation_context_offline.py
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m ruff format --check --no-cache src/applications/tillegal/conversation.py tests/graph/test_conversation_context.py examples/conversation_context_offline.py
```

`-X utf8` tránh console Windows cp1252 không in được tiếng Việt. Ví dụ chạy hai
lượt thật qua service và graph production, provider/retrieval/Verify hoàn toàn
fixture. Lượt 1 bypass, lượt 2 resolve và vẫn thực hiện pipeline riêng, in
resolution, trace, workflow/verification status và câu trả lời dùng renderer
hiện có. COMPLETE chỉ là run status; legal gates fixture vẫn UNKNOWN.

Kết quả cuối (offline):
- Tests mới: 48 passed.
- Regression: 597 passed trong 110.49 giây, không warning/failure.
- Ruff check: pass; Ruff format --check: 3 files already formatted.
- Ví dụ hai lượt: pass với -X utf8, Verify run COMPLETE và các legal gates vẫn
  giữ nhãn fixture thực tế; không tuyên bố VERIFIED.
- Không có failure baseline cần sửa. Không chạy live, full-repo test suite,
  mypy, HTTP API hoặc FE → BE → AI E2E.

Lệnh regression đã chạy:

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m pytest tests/graph tests/unit/applications/tillegal/test_query_refine.py tests/unit/applications/tillegal/test_evidence_multiround.py tests/unit/applications/tillegal/test_summary_native.py tests/unit/applications/tillegal/test_query_search.py tests/unit/applications/tillegal/test_query_search_semantic.py tests/unit/applications/tillegal/test_query_hardening.py tests/unit/applications/tillegal/test_query_planning_guards.py -q -p no:cacheprovider
```

## Giới hạn và bước tiếp theo

- Chỉ hội thoại tuyến tính theo history caller gửi, không memory/cache.
- Không có nội dung ngoài history, không tự tìm lịch sử cũ.
- BE chịu trách nhiệm lưu, phân quyền, đúng thứ tự và tách current prompt.
- Khi hỗ trợ phân nhánh, BE phải lấy ancestry theo parentMessageId, tránh
  trộn lịch sử toàn conversation. Chưa sửa BE trong phạm vi này.
- Chưa có POST /consultation hoặc CLI history flag. API sau gọi service này,
  không gọi script CLI; bổ sung route/schema/lifespan, projection citation và
  mapping lỗi riêng. Provider được tạo/đóng qua lifecycle application lúc đó.
- Giữ entrypoints và envelope cũ; consumer chỉ đọc envelope conversation khi
  gọi service mới. Không diễn giải lại artifacts cũ và không sửa report binding.

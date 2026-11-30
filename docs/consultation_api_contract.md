# Consultation API handoff to Backend

Baseline: `feature/conversation-context`, HEAD `9ad56ed`, plus existing uncommitted
shared-profile/API changes. This document describes the hardened local HTTP
contract. No BE/FE changes, deployment, live/model/database acceptance or commit
are implied.

## Internal BE-to-AI boundary

POST `/consultation` calls the existing ConversationService and legal
Orchestrator. It is not a direct browser endpoint. `single_agent` and
`multi_agent` select the same configured profile. History policy is unchanged:
empty history bypasses resolution; supplied bounded turns are used only to
resolve the current question, never as legal evidence. Ambiguity returns
clarification without executing the legal workflow.

Configure `AI_SERVICE_TOKEN` as an environment secret on the AI server and the
matching `X-AI-Service-Token` header on the BE HTTP client. The setting is stored
as SecretStr, not placed in YAML. The compare uses constant-time digest
comparison. A missing server token gives 503; missing/wrong request token gives
401. These checks apply even if live_enabled=false or fixtures are injected;
offline tests may explicitly override the authentication dependency. Health and
ingestion endpoints keep their existing policies. No user JWT/login/RBAC was
added. Use authenticated transport/TLS at deployment; do not expose the service
credential to FE or log it. Token rotation/revocation is server configuration,
not controlled by request bodies.

API live authorization still requires ORCHESTRATOR_LIVE_ENABLED=true and valid
server provider/retrieval configuration. A token does not authorize changing
live mode, model/provider, retry/cost limits or artifact paths.

## Request

Headers:

```http
Content-Type: application/json
X-AI-Service-Token: <BE_TO_AI_SERVICE_TOKEN>
X-Request-ID: <validated-correlation-id>
```

```json
{
  "prompt": "Câu hỏi hiện tại",
  "workflow_mode": "multi_agent",
  "history": [{"role": "user", "content": "Ngữ cảnh người dùng đã cung cấp"}],
  "as_of_date": "2026-11-30"
}
```

prompt and history retain the existing ConversationRequest validators. Unknown
fields are forbidden. Runtime controls/credentials sent as body fields are
rejected; validation errors never echo the submitted fields or raw values.
as_of_date is optional; the server uses Vietnam today when omitted. History
limits are validated again by ConversationService/ContextLimits. JSON history
turns are only user/assistant, with existing count/character/byte limits.

## Success envelope: consultation-v1

HTTP 200 is a completed **business outcome**, including clarification, partial
answer from an INSUFFICIENT Judge, abstention, or Verify COMPLETE with an adverse
legal verdict. It does not mean the whole response has been legally VERIFIED.

```json
{
  "schema_version": "consultation-v1",
  "content": "Bản đọc cuối sau Verify hoặc câu hỏi làm rõ",
  "citations": [{
    "id": "R1", "index": 1,
    "documentTitle": "Tên văn bản từ nguồn",
    "articleReference": "Điều 4; Khoản 1",
    "sourceUrl": null, "citedText": "Đoạn nguồn thực tế",
    "validityStatus": "unknown"
  }],
  "request_id": "request-example",
  "run_id": "consult-example",
  "as_of_date": "2026-11-30",
  "workflow_status": "COMPLETED",
  "history_used": false,
  "used_history_turns": [],
  "verification_status": "COMPLETE",
  "verification_overall_status": "UNVERIFIED",
  "stop_reason": "judge_sufficient"
}
```

Compatibility: content/citations and citation camelCase names remain unchanged.
CitationResponse validates id (nonempty), index (positive), optional/null title,
article reference, URL and cited text. This projection preserves the draft's
citation IDs/content; missing locations use null. validityStatus permits
active/expired/amended/unknown; current mapping conservatively returns unknown,
never derives active from semantic SUPPORTED. No carrier, raw source archive,
provider response/header or internal artifact path is returned.

workflow_status permits only COMPLETED / CLARIFICATION_REQUIRED in this success
envelope. verification_status is execution: NOT_RUN / COMPLETE / PARTIAL / ERROR /
SKIPPED. verification_overall_status is the separate nullable legal verdict:
VERIFIED / UNVERIFIED / INVALID / UNAVAILABLE / INSUFFICIENT_EVIDENCE.

Clarification: content is the clarification, citations=[], workflow_status is
CLARIFICATION_REQUIRED, verification_status=NOT_RUN and verdict=null. The actual
history_used/used_history_turns are preserved. No legal workflow is run.

Abstain: content explains the limited outcome, citations=[], workflow_status is
COMPLETED, Verify is SKIPPED (or NOT_RUN if disabled). An INSUFFICIENT answer
retains its limitations in content. INVALID with Verify COMPLETE remains HTTP
200 and is never renamed VERIFIED.

## Technical error envelope: consultation-error-v1

```json
{
  "schema_version": "consultation-error-v1",
  "request_id": "request-example",
  "run_id": "consult-example",
  "error": {
    "code": "QA_PROVIDER_UNAVAILABLE",
    "message": "Dịch vụ model tạm thời không khả dụng.",
    "retryable": true
  },
  "partial_result": null
}
```

No partial draft is exposed on errors in v1: partial_result is always null and
there is no content/citations pretending to be completed. Existing internal
artifacts/ledger ownership remain available for audit. This avoids BE saving an
uncompleted technical result as a normal assistant answer. run_id is null before
admission/execution (validation/auth/disabled/busy); once a run is created the
error retains its ID. X-Request-ID/body/log request_id match.

| HTTP | Public code | Meaning / retryable |
|---|---|---|
| 401 | QA_SERVICE_UNAUTHORIZED | Missing/wrong service credential; false |
| 422 | QA_INVALID_REQUEST | Invalid request/history/query input; false |
| 500 | QA_INTERNAL_ERROR | Unknown/internal error; false |
| 502 | QA_UPSTREAM_INVALID_OUTPUT | Invalid provider schema/reference/quote; false |
| 502 | QA_UPSTREAM_FAILED | Other classified upstream failure; false |
| 503 | QA_SERVICE_UNAVAILABLE | Disabled/misconfigured service or real call/cost budget exhausted; false |
| 503 | QA_SERVICE_BUSY | Inflight limit; true, Retry-After: 1 |
| 503 | QA_PROVIDER_UNAVAILABLE | Classified transient provider error; true, Retry-After: 1 |
| 503 | QA_DATA_SERVICE_UNAVAILABLE | Classified database read failure; true, Retry-After: 1 |
| 504 | QA_TIMEOUT | Provider/context/workflow timeout/deadline; true |

Mapping is pure and centralized in consultation_errors.py, using exact emitted
codes, not exception text. Current errors from query diagnostics, Summary,
Judge and Verify report are inspected; earlier failed attempts that recovered
are not used to fail a successful final output. Wrapper VERIFY_PARTIAL/skipped
markers do not hide an actual root GEMINI_HTTP_503. A technical workflow ERROR
never becomes a success 200; unknown technical codes fail closed as 500.
Timeout outranks config/output/transient categories when multiple current root
codes coexist. Detailed original codes stay in internal workflow artifacts, not
raw provider messages in the response.

Context input errors are 422, provider timeout 504, provider error 503, invalid
context model output 502 and missing resolver configuration 503. The current
history boundary masks some provider details as CONTEXT_PROVIDER_ERROR; this
API cannot infer an unpreserved HTTP subtype and does not alter history logic.
Response serialization/contract failures are also sanitized to 500.

retryable is advisory. No automatic whole-HTTP-request retry was added; retries
can incur more model cost. BE should apply deliberate limited retry/UX and must
not return a mock legal response when AI returns non-2xx. In particular remove
the existing BE HttpRequestException-to-mock production fallback in a separate
BE change. This task does not modify BE or FE.

## OpenAPI, invocation and tests

Development OpenAPI documents the API-key header, typed success/citation/error
schemas and example bodies for success, clarification and error statuses.
Production docs visibility remains controlled by existing app settings.

Example request (documentation only; not executed during implementation):

```powershell
$headers = @{ 'X-AI-Service-Token' = '<BE_TO_AI_SERVICE_TOKEN>'; 'X-Request-ID' = 'be-test-001' }
$body = @{ prompt = 'Câu hỏi pháp luật'; workflow_mode = 'multi_agent'; history = @(); as_of_date = '2026-11-30' } | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/consultation' -Headers $headers -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

Keep the BE HTTP timeout/proxy timeout longer than the configured AI workflow
deadline (default 240s), with a response margin. That deadline includes context
resolution; provider I/O limits are separate and unchanged. Authentication does
not change CLI live opt-in. Concurrent admission/disconnect/shutdown behavior
is retained; cancelling await does not prove provider sync I/O was cancelled.

Offline checks:

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m pytest tests/integration/test_consultation_contract.py tests/integration/test_consultation_profile.py tests/unit/test_orchestrator_profile.py tests/graph/test_conversation_context.py -q
```

Tests use fixture providers, real graph outcomes where applicable, and explicit
auth dependency override only in pre-existing offline API fixtures. No fake
legal authority/version proof is used to force VERIFIED. Live/API-model/DB and
FE-BE-AI E2E acceptance have not been run.

## Recorded verification

Before this task: 98 baseline API/config/history tests passed. After hardening:
213 relevant regression tests passed across API, shared configuration, history,
CLI/recovery and temporal suites; the additional HTTP 408/504 mapping cases are
checked separately. Scoped Ruff lint/format and Git whitespace checks were run.
No static type checker, live acceptance or full-repository test claim is made.

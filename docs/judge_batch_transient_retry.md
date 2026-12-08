# Judge batch transient retry

Provider GenerationError is wrapped with failure_stage=provider and allowlisted
HTTP metadata, while original batch/partial-coverage diagnostic records remain.
MultiRoundNodes.judge routes classified GEMINI_SERVICE_UNAVAILABLE and
GEMINI_RATE_LIMITED to the existing judge_retry node when the run-wide
max_judge_retries budget permits. No old carrier is published during failure.

A retry repeats the entire current-round assessment from the unchanged archive.
It does not issue another Search or resume from an unbound partial verdict.
Successful earlier batches can therefore be called again, consuming additional
requests. Generation ledger, existing provider transport retries and workflow
shared deadline still apply; this change does not raise any budgets.

Counter/planning errors, invalid output, auth errors and ambiguous timeouts are
not added to this retry allowlist. Exhaustion stops with the original classified
error, no Summary, and no fabricated current-round verdict. Audit retains failed
attempt diagnostics and a separate judge_retry event. HTTP status is retained in
failure diagnostic.provider; a failed workflow has no final carrier, so the older
CLI judge_http_status projection can still be null.

Tests use fake providers/counters, including a failure on round two followed by
success, identical archive on retry, no extra Search, exhausted retry budget,
nonretryable failures, and safe provider diagnostics. No live API validation.

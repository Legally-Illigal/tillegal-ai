# Verify service failure recovery

503 is a completed provider HTTP failure, not a semantic verdict or proof of missing evidence.

- Verify still stops new claim calls after two consecutive errors.
- Those claims now have VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS and execution_state SKIPPED.
- max_claims/max_calls limits retain VERIFY_BUDGET_EXHAUSTED; technical dimensions/run status remain ERROR/PARTIAL.
- Recovery removes only the new skip marker when classifying root errors. At least one root must exist and every root must belong to the existing transient allowlist.
- Auth, schema/reference/integrity, timeout and genuine budget failures do not become retryable. Historical reports with ambiguous VERIFY_BUDGET_EXHAUSTED remain nonretryable.
- Retry uses the existing max_verify_retries budget (default 1) and original snapshot, with max(1 second, configured retry backoff), bounded by remaining workflow time. Cancellation/deadline prevent the next Verify pass. No provider retry layer or Search retry is added.
- Retry rechecks the draft; previous successful/failed claim reports remain in history. This does not reuse or silently relabel old results as a new pass.
- User display explains provider errors and claims skipped after errors instead of describing both as missing evidence. Neither UNKNOWN nor technical failures become VERIFIED.

Offline regression: tests/graph/test_verify_service_recovery.py covers four claims, two 503 failures then skipped claims, successful retry and exhaustion, nontransient roots, true call budget and preserving prior success/history. Providers are synthetic; no paid request was made. Existing recovery interruption/deadline, report integrity and request-scoped telemetry tests are also run.

To use retry online, keep --with-verify --repair-mode --max-verify-retries 1 in the CLI. This does not guarantee availability of Gemini; persistent 503 still ends with a clear error and unverified draft.
Validation on final code: 117 tests passed across test_verify_service_recovery, test_recovery_workflow, test_verify_report_and_scope, test_final_display and test_verify_temporal (79.30 seconds). Ruff check and format checks passed. Full repository suite was not repeated for this patch; no live calls were made.

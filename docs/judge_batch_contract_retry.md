# Local Judge contract retry (batch carrier v3)

The saved run multi-10101e5d21b14043962721d7736d0a07 failed in local batch 3
of Search round 3: coverage=none with nonempty evidence_ids. This revision
keeps the strict validator. It does not remove IDs or change coverage in code.

Local instructions now distinguish relevant evidence from documents merely read
and rejected as irrelevant. A classified schema/reference/consistency/JSON error
can trigger exactly one local contract retry. The provider receives the same
batch evidence, question, issues, date, catalog and output schema, plus code-owned
validation feedback. The failed model text is not included as new instructions.
No contract retry is performed for provider/auth/quota errors, timeouts or oversized
outputs. Cross-assessment and final-synthesis retries are not added in this change.

The corrected response must pass the original validators. Repeated failure stops
without a global verdict. Every extra generation uses the existing pacer, ledger
and run deadline. The retry request is counted in full and must fit the same
input budget/reserve; otherwise it fails JUDGE_BATCH_RETRY_INPUT_LIMIT without
cutting evidence. No request/cost/token limit is raised implicitly.

The batch record binds both original and accepted request digests/count receipts,
failed bounded output and deterministic feedback. Offline restore verifies that
the original really failed with that error, rebuilds the exact retry request and
validates the accepted output. The single-batch fast path also binds the accepted
retry request rather than the rejected initial request. Provider-call telemetry
includes contract retries.

New carriers use multi-round-batched-v3. The frozen related_batches_v2.py reader
preserves historical prompt/request digests, and v1 readers remain unchanged.
Actual v2 carriers from rounds 1 and 2 of the failed run were restored offline.
No live API/DB call was made during implementation. Existing commands and batch
flags continue to work; no new user configuration is required.

Tests cover the saved none-with-IDs failure pattern, invalid JSON/schema,
one retry only, unchanged source payload/schema, no quota-error retry, accepted
request binding, and tampered retry receipts. Passing tests does not guarantee
a stochastic model will return valid or legally correct answers on every call.

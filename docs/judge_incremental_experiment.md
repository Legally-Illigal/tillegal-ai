# Incremental direct Judge experiment

With Judge packing disabled, the first successful insufficient verdict is retained
in graph state as `last_assessed_carrier`. After the next Search round, Judge sends
that report plus new evidence. Original source content remains unchanged in the
archive and final carrier for Summary and citation reconstruction.

Old content is resent when observed structural links or conflict diagnostics
connect it to newly supplied evidence, or when its issue associations expand.
Other old sources travel as ID/metadata references, explicitly marked as unread in
this request. The model must retain unresolved gaps and cannot invent quotations
from reports. An old unread source cannot be assigned to an issue absent from the
previous report. These guards do not prove semantic correctness.

Reuse requires the same request, question, issue plan and date, an exact prefix of
previous Search rounds, unchanged old source payloads and a restored non-error
carrier. Incompatible scopes fall back to full evaluation. Retries keep the last
successful carrier; an ERROR verdict never becomes reusable memory.

This is wire-level compression, not archive deletion or multi-round batch cache.
Known structural links cannot detect all cross-document legal relationships. If
the report/new sources are insufficient, Judge must request the missing context
rather than mark the issue sufficient. There is no automatic second read of an
arbitrary old source inside the same Judge invocation.

Telemetry records `incremental_context` (new, reread and report-only IDs).
This mode remains subject to existing token limits, retries and budgets. Reports
can themselves grow, and a compact request can still exceed the token cap.

Offline replay of `multi-84eeac2e3d7b4cd6bd02aa910927bc6f` reduced serialized user
payload from 43,031 to 31,068 bytes (10 new sources, 10 old references). These are
bytes, not provider token measurements. No live API test was performed.

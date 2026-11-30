# Structured legal lookup and runtime integrity

Explicit legal citations now produce a Query objective with issue ownership through Search and Accumulator. Exact lookup resolves source, structure and legal locator inside a bounded read-only PostgreSQL snapshot. The structured response requires matching source and locator bindings, eligibility, a verified content digest, and the binary exact-match indicator. The resolver compares chunk content against stored block spans, including parser-rendered complete table rows. Ordinary ranked responses retain their score semantics.

The patch also adds sanitized database diagnostics, a compatibility check for recognized Supabase REST and DSN identities, safe citation URL projection, and clearer exact-quote instructions for Verify.

508 focused tests passed after hardening. Ruff lint, format and diff checks passed. The frozen Can Tho case passes and remains SOURCE_UNRESOLVED on the current live registry. A substitute exact lookup passed through the real Supabase runtime. Dense remains STALE. Trusted temporal resolution is unavailable in live Verify and UNKNOWN is preserved. The original failing quote model reply and context were unavailable for replay. External frontend rendering was not verified. Split table rows fail closed. The repair involved no database writes and no paid Gemini calls.

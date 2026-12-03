# Precommit portability

Regression inputs are versioned under `tests/fixtures/shared_supabase`. Full local `_evidence` and helper scripts are excluded from the commit. Judge payload serialization is fingerprinted; its recorded whole-request count remains 8,203. The API projection fixture retains native reported status and absent trusted proof. Exact Lookup now uses the required public source subset instead of a workstation-only corpus; missing data fails rather than skips.

The complete test suite was inspected for file reads, absolute workstation paths, dotenv loading, and local snapshots. Remaining filesystem reads use tracked source/config/fixtures or temporary test outputs. Environment behavior tests inject dummy values; they do not require a real `.env`.

A clean checkout is materialized from the Git index, with no `.env`, `_evidence`, or old workspace data. Tests use the existing Python dependency environment, with source loaded from the clean checkout and provider/database credentials removed. No LLM or Supabase operations are part of this validation.

Ruff lint of the whole checkout passes. Format checks pass for all 427 Python files. A broader `ruff format --check .` also inspects Markdown and reports eight existing Markdown example files; these unrelated documents are intentionally unchanged. SQL under `PROPOSED_*` remains review-only; the versioned BM25 migration mirrors the reviewed shared contract and has not been deployed.

Final clean-checkout result: **1,476 passed in 228.00 seconds, zero skipped**. All executable/configuration/fixture files match the staged tree after Git CRLF normalization. Only acceptance documentation was updated after this run.

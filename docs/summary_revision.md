# Bound Summary revision (7B)

Entry point: response.revision.revise(agent, previous, carrier_dict, report, targets).
Validation uses the full 7A report validator and the exact previous carrier/draft
binding before any provider call. Output READY has a candidate only; caller must
Verify again. NO_CHANGE publishes no new version. Errors publish no draft.

Initial draft keeps schema 2/version 1. Revised snapshots use schema 3/version >1
(maximum 32). IDs are version-scoped C2_1 / R2_1, etc. All units get new IDs in a
new version, including retained units; history preserves the exact previous IDs.
No ID silently changes meaning. Untargeted units must remain byte-exact in text,
issues, cited evidence and statement_type. Changed units may only refer to target
issues and usable evidence. Model validation does not prove semantic correctness.

Revision input uses previous_draft + verification_report as a bound pair; snapshot
replay/Verify intake can reconstruct version >1 without running a revision again.
Renderer/public schema/Verify binding all enforce matching version/schema and
code-owned ID generation. SummaryAgent's initial interface remains unchanged.

Tests: python -m pytest tests/graph/test_summary_revision.py -q

Dependency: existing uncommitted 7A report_validation/integration safety fix is
used for check_report. It is not staged as part of the revision commit. A clean
checkout of the commit alone does not contain that prerequisite yet.

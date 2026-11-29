# Accumulated context for Verify

This opt-in extension follows 7B. Baseline: `c1d57a6` (bound report validation and request-owned attempt telemetry are committed prerequisites). No uncommitted prerequisite is required.

## Actual flow

`Summary → Verify(citation-only, optional expanded scope) → recovery policy`

For a searchable context gap, the existing bounded graph runs `plan → Search → Accumulate → Judge → context selection → Verify`. If no newly eligible context can be selected, it stops with `NO_NEW_ELIGIBLE_VERIFY_CONTEXT`. The current bound draft/report remain available and selection diagnostics are retained in the numbered `verify_context` event. Search counters and the original workflow deadline are never reset. Summary revision remains available; Faith-Search/source replacement has been removed. Unavailable sources stop without changing citations.

`AccumulatedVerifyAgent` is explicitly injected through the existing production bootstrap. Ordinary `VerifyAgent` and old CLI commands retain their reader and report behavior. The accumulated agent uses the configured reader for identity checks in the cited scope, suppressing that reader's additional blocks to obtain a genuine citation-only assessment. Its second semantic assessment receives only deterministic accumulated context; it performs no retrieval or resolver calls.

## Selection and schemas

`verify-context-v1` binds the original Summary/carrier and records configuration, cited passages, candidate classification, structural reason, source identifiers, content hashes, actual content representation, occurrences and omissions. The carrier is reconstructed through the existing one-/multi-round dispatcher; caller-provided flattened maps are not trusted.

Eligible evidence must have the same document, nonempty snapshot and structure. Available version/component identifiers must agree (including metadata values); conflicting date/status metadata is rejected. Both missing legal-version identifiers can remain unknown: matching a stored snapshot is not a legal-version proof. Supported structural relationships are the same stored node, the same stored block without conflicting nodes, or explicit parser `context_block_ids` links to stored `block_ids`/`block_id`. No parent/sibling relationship is inferred from adjacency, names, scores or UUIDs. Different documents are alternatives; different snapshots, unproven structure and conflicting metadata remain unknown. Alternative/unknown text never enters expanded assessment.

E2 retains its own evidence/context ID, hash, representation and provenance. It is not relabeled as E1 or inserted into the draft's citations. Single-round carriers are accepted without manufacturing occurrences when historical provenance is unavailable.

`verify-expanded-v1` contains the original `verify-v1` citation-only report under `cited_report`, a bound `context_pack`, and `expanded_claim_reports`. Top-level `claim_reports` and `overall_status` remain citation-only. Expanded `content_supported` describes the supplied context scope, not citation correctness or full legal verification. Unassessed, omitted or truncated scopes cannot claim full context support. `context_selection_complete` means the configured available selection was not cut; it does not mean all legal conditions/exceptions were retrieved.

Binding includes exact Summary hash/version, carrier hash, context-pack hash, codec and explicit expanded policy/schema versions. Context configuration and diagnostics are part of the hash. Changing the carrier/pack requires a new Verify pass even when draft version stays 1. `check_report(..., context_pack=expected_pack)` additionally pins replay to an expected selection. Legacy `verify-v1` cannot be used as an expanded report. Deep original report/verdict checks remain active; expanded quotes are resolved against their own IDs, offsets, text and hashes. Reports are structural/policy validations, not cryptographic attestations of provider semantic judgments.

## Limits, ownership and stopping

Defaults: 12,000 context characters per claim, 128 scanned candidates per citation, two selected expansions per citation, four citations, ten claims, ten semantic calls across BOTH scopes, and a 2 MB serialized pack limit. Configurable hard bounds are enforced. Cited passages reserve capacity first; candidates are ordered deterministically by evidence ID, with exact identity/payload deduplication. Scan/item/character caps, truncation and omitted passages are explicit. Pack building is pure bounded CPU work off the event loop; it spends no Search round. Existing configured identity reader operations retain their own I/O limits.

Citation-only calls have priority. Expanded calls consume the remaining call/time budget and use distinct verification IDs with request/claim-owned ledger entries. Fixture invocations can have zero paid attempts; usage/cost are recorded only when provided. No global ledger delta is used. Cancellation prevents further provider calls and publishing a late report, but cancelling an await does not prove an in-flight sync provider operation stopped.

Expanded gaps drive existing recovery planning. If extra context supports previously unsupported content, this task stops with `EXPANDED_SUPPORT_CITATION_ATTRIBUTION_UNRESOLVED`: the original citation remains unresolved, with no automatic citation/draft rewrite. Newly retrieved but ineligible context stops without another semantic call. Summary revision remains a separate capability. Source replacement recovery has been removed; unavailable sources stop explicitly without changing citations.

## Offline fixture and artifacts

From the worktree, using the existing environment:

```powershell
& 'D:\Trang\TilLegal (Legal AI)\tillegal-ai\.venv\Scripts\python.exe' -m examples.orchestrator_context_offline
& 'D:\Trang\TilLegal (Legal AI)\tillegal-ai\.venv\Scripts\python.exe' -m scripts.run_multiround --with-verify --repair-mode --expand-verify-context
```

The synthetic production-graph fixture retrieves E1, then E1+E2 on post-Verify Search. Its stored snapshot/node links are explicitly fixture metadata, not synthesized production proof. E2 reaches the second semantic payload and is quoted by its own ID. Expanded support improves, citation-only support does not, and draft version stays 1. This demonstrates contracts/routing, not legal quality.

CLI artifacts include numbered per-pass input/output events, `verify/input.json`, `verify/context_pack.json`, `verify/binding.json`, `verify/report.json`, telemetry, and immutable per-pass `recovery/NN/` snapshots containing their exact report/pack. Display appends separate citation-only/expanded results without mutating the original Summary. Runtime artifacts stay untracked under `tmp/`.

Live remains opt-in through the existing `--allow-live` safeguards plus `--with-verify --expand-verify-context`; extra semantic calls may occur within the shared budget. This change has not been tested with live APIs or database access. Missing snapshot/structure data may prevent expansion on real corpus records. URL accessibility, source authority, legal-version lineage and temporal applicability still require independent resolvers/proof and remain unknown; no complete-answer VERIFIED status is manufactured.

## Validation recorded for this change

The targeted graph context suite passed 28 tests; the additional remaining-deadline preflight test also passed (29 new cases total). The broader `tests/graph tests/unit/applications/tillegal` run passed 1,102 tests with one failure: `test_verify_interruption_no_late_finalization[False]` assumes Verify is reached within a 0.3-second whole-workflow deadline. The same failure was reproduced on a temporary clean archive of baseline `c1d57a6`; no baseline source/test was changed. Separate new cancellation and concurrent ledger tests passed. Scoped Ruff lint/format and Git whitespace checks are run before commit. No live/API/database acceptance checks or static type checker were run.

> Current generation uses carrier v3 with a bounded local contract retry.
> See [judge_batch_contract_retry.md](judge_batch_contract_retry.md). The structural/overlap rules below remain in force.

# Judge batch v2: structural relations, overlap and cross-checks

The existing batch mode now uses `related_batches.assess_batches`, invoked by
`MultiRoundNodes.judge`. It retains v1 readers and the same source IDs/archive.
New runs publish `multi-round-batched-v2`; old v1 requests and digests are not
reinterpreted. Selection mode remains available only for historical comparison.

## Source relationships

`evidence_relations.relations` reuses the existing Verify context relation policy:
same document, known matching snapshot/structure, consistent version/date fields,
then same stored node/block or explicit parser context-block links. It does not
infer relationships from adjacency, similar titles, scores, or plain-text legal
references. Unknown metadata is not treated as proof of a relation.

Planning tries the whole archive first, then keeps structural components together
where possible. Oversized components may split between whole atomic conflict
units. Each primary evidence ID is assigned exactly once, while neighbouring
atomic units can appear as overlap in multiple batches. Full passages remain
unchanged. Default overlap is at most 4 extra evidence IDs and 2000 extra measured
tokens per batch, always within the input limit minus reserve. Rejected overlap
does not remove the source from its primary batch.

## Explicit cross assessment

Local outputs have a separate schema: verdict plus cross_checks. A request must
name a supplied source ID, a valid issue, and target IDs in the archive catalog;
unresolved textual references are recorded rather than converted into fabricated
source IDs. The catalog is metadata only, not evidence the model has read.

Known structural edges split across batches automatically create cross-checks.
One bounded request rereads both original source sets for each selected check.
Its resolution is explicit RESOLVED/UNRESOLVED. Missing archive targets cannot be
resolved by guessing. Default limit is 8 unique checks and 4 cross requests per
round. Excess check count fails explicitly. Checks left by request limits, missing
references or unresolved replies remain pending. Pending checks block full
coverage for affected issues. Scope violations are rejected, not silently relabelled.

Final synthesis gets local reports, cross reports, pending checks and original
source passages, including the structural closure of relevant evidence. If this
cannot fit, the run stops with a classified limit error instead of dropping the
exception/condition passages. Structural closure and all-source coverage do not
prove that a model understood every semantic dependency correctly.

## Bounds and compatibility

The existing input byte/token caps, overall deadline, shared generation pacing,
and ledger limits remain in force. More cross calls consume the existing ledger;
no cost/request budget is raised implicitly. Planning has at most 8 batches and
64 count operations per round. Failed requests leave audit diagnostics and never
reuse a prior round's verdict. Restoring the new carrier reconstructs relations,
primary coverage, overlap scope, cross requests, resolutions and final request
without API calls. Existing Verify report binding continues hashing the complete
final carrier. Unresolved-check limitations are code-owned in Summary and checked
again by the existing renderer/Verify intake.

Configuration (same PowerShell session before the existing command):

```powershell
$env:ORCHESTRATOR_JUDGE_CONTEXT_PACK_ENABLED = 'true'
$env:ORCHESTRATOR_JUDGE_CONTEXT_MODE = 'batch'
$env:ORCHESTRATOR_JUDGE_INPUT_TOKEN_LIMIT = '16000'
$env:ORCHESTRATOR_JUDGE_BATCH_MAX_OVERLAP_TOKENS = '2000'
$env:ORCHESTRATOR_JUDGE_BATCH_MAX_CROSS_CHECKS = '8'
$env:ORCHESTRATOR_JUDGE_BATCH_MAX_CROSS_REQUESTS = '4'
$env:ORCHESTRATOR_VERIFY_MAX_CONCURRENCY = '1'
```

Tests use synthetic rule/exception sources and injected models/token counters.
They verify transport, source scope and blocking rules, not legal reasoning.
`python -m scripts.replay_judge_batches` now replays v2 using the labelled byte/3
heuristic and nonsemantic fixture verdicts. No new live API/DB calls are made by
that script. Live token counts, quality and quota behaviour still need a separate
user-run validation. Summary retains its own input budget.

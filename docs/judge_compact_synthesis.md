# Compact Judge batch synthesis

Judge defaults to `batch` with context packing enabled. To override an existing PowerShell session: `$env:ORCHESTRATOR_JUDGE_CONTEXT_MODE = "batch"`.

Local batches still read original evidence. Structural overlap and bounded cross checks still read related original passages together. Final synthesis receives validated local verdicts, cross-check verdicts and resolutions, pending checks, and evidence IDs, without raw source content or duplicate provider receipts. The original archive and content remain in the carrier for Summary and Verify.

Pending cross checks still block full issue coverage. Final issue references must be drawn from evidence assessed for that issue. Batch reports are model assessments, not legal evidence; downstream claims must still cite original evidence and undergo Verify. Compact synthesis cannot guarantee retrieval completeness or semantic correctness.

New artifacts use `multi-round-batched-v4` / `judge-batch-manifest-v4`. The v3 codec remains frozen in `related_batches_v3.py` so old request digests and binding can be reconstructed. All carrier consumers accept v4.

The final request still has a measured token and byte guard. If reports themselves exceed the budget, it fails explicitly rather than silently dropping a batch, source assessment, or unresolved check. This implementation does not add hierarchical synthesis.

Offline replay of the previously failing 4-batch / 20-evidence run reduced serialized request size from 32,177 to 11,117 bytes. These are byte counts, not provider token measurements. Historical v3 carrier restoration passed. No live API run was performed for this change.
> Current batch mode is v2 with structural overlap and cross assessment.
> See [judge_related_batches.md](judge_related_batches.md). This document records the v1 baseline.

# Full-archive Judge batches

Enable on the existing orchestrator:

```powershell
$env:ORCHESTRATOR_JUDGE_CONTEXT_PACK_ENABLED = 'true'
$env:ORCHESTRATOR_JUDGE_CONTEXT_MODE = 'batch'
$env:ORCHESTRATOR_JUDGE_INPUT_TOKEN_LIMIT = '16000'
$env:ORCHESTRATOR_VERIFY_MAX_CONCURRENCY = '1'
```

Keep top_k=10 and max_search_rounds=3 / max_judge_searches=2. The flag
remains opt-in. When enabled, the new default mode is batch; explicitly select
`selection` only to compare the previous prefix-selection implementation.
Existing packed and legacy carriers remain readable; no stored artifact is rewritten.

## Execution

`MultiRoundNodes.judge` calls `batches.assess_batches`. It freezes the current
archive through detached projections and uses the existing issue/rank order and
atomic identity-conflict groups. Requests keep whole source passages. If all
sources fit, a single global Judge request is used. Otherwise partition by whole
atomic units, evaluate every local batch, then synthesize a final verdict.
Batch local labels never serve as the global verdict. Final synthesis receives
all batch reports plus the original full passages of every source marked relevant
in issue_checks and every known conflict group. This lets the final model compare
raw sources rather than only prose summaries. Local uncertainty can be resolved
at synthesis; all final references must exist in its actual source payload.

Each round assesses all distinct evidence IDs exactly once locally, including
new sources. Evidence is deliberately reassessed across rounds with the new
archive; verdicts are not cached/reused across changed archives. Top_k is per
search query, not the total evidence count of a workflow.

The manifest records archive/round/profile digests, batch coverage, source IDs,
token receipts, request digests, validated local verdicts, and final synthesis.
`multi-round-batched-v1` restore checks full partition, atomic conflicts, local
requests/results and final result offline. Summary receives only sources usable
in the final verdict. Existing Verify draft/carrier hashing remains authoritative.
Source coverage is not proof of semantic understanding or legal correctness.

## Bounded failure and quota

- Existing input token cap and 512-token reserve are respected for every request.
- At most 8 batches, 32 packing/count operations per round. The configured packing
  timeout bounds planning; the existing orchestrator deadline bounds the run.
- Oversized individual passages/conflict groups return JUDGE_BATCH_ATOMIC_UNIT_TOO_LARGE.
- If all relevant raw sources plus reports cannot fit the final synthesis, return
  JUDGE_BATCH_SYNTHESIS_INPUT_LIMIT (or BYTE_LIMIT). Do not drop relevant sources.
  Recursive synthesis/cross-source subplans are not implemented in this revision.
- Failed or unfinished batches produce audit status and unassessed IDs. No global
  carrier is published, and an earlier round's verdict is never substituted.
- Runtime shares a conservative 12-generation/minute pacer per model within the
  server process across Query/Refine/Judge/Summary/Verify, including HTTP retries.
  It does not coordinate other processes, external callers, countTokens quotas,
  or account daily quotas. Provider quota errors remain authoritative.
- The existing total ledger limit (20 attempts and cost reserve cap) is unchanged.
  Batch and synthesis calls consume it. Increasing Search rounds does not increase
  the ledger. Runs may stop on budget/deadline; no successful partial claim is faked.
- Summary still has its own 16k input limit; a very large usable source set can
  exceed it. This change does not claim to solve downstream context overflow.

## Validation

No new API/DB calls were made during development. Tests use synthetic providers
and counters. Replay source data without new retrieval:

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -m scripts.replay_judge_batches `
  --run 'tmp/summary-judge-online/multi-adafcf283ef149d3b3c0e618ddb43354' `
  --output 'tmp/judge-batch-replay-adafcf.json'
```

The CLI uses an explicitly labelled byte/3 heuristic and nonsemantic fixture
verdicts. It verifies coverage and carrier restore, not Gemini token counts,
answer relevance, or production success. For the recorded run it covered
16/16, 32/32, and 43/43 passages. Measured live counts and legal quality require
a separate user-run test with the new batch mode.

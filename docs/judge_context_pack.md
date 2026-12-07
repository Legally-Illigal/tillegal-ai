> The default enabled mode is now `batch`; see [judge_batches.md](judge_batches.md).
> This document describes the retained opt-in `selection` baseline and its old manifest.

# Judge context packing v1

Opt-in: `ORCHESTRATOR_JUDGE_CONTEXT_PACK_ENABLED=true`. Default is false;
legacy prompts, full-context adapters and existing byte limits remain unchanged.
Set the input limit explicitly: `ORCHESTRATOR_JUDGE_INPUT_TOKEN_LIMIT=16000`.
Packing never changes Search top_k, date, number of rounds or the archive.

## Execution and scope

`MultiRoundNodes.judge` invokes `ContextPacker.pack` before evaluating the
current round. An injected async counter receives the exact secret-free native
Gemini request body. Production injects `BudgetedGeminiCompletion.count_request`;
tests inject deterministic counters. No generation is performed by the packer.
`JudgeAgent` checks that the provider reconstructs the identical prepared request
before `generate_prepared`. The provider counts and generates the same body.

The pure `project_context` keeps whole source content and existing source/date/
usage/scope/warning fields. It adds the storage snapshot identifier when present,
without treating it as verified legal-version evidence. It compresses repeated
occurrence links to one per evidence, unions retrieval-intent issue associations,
and removes opaque request-ID history from the prompt. Full provenance and query
text history remain available; the full native archive remains in the carrier.

Selection uses `issue-round-robin-atomic-conflicts-v1`. Each ranked retrieval
response is a separate lane. Rank is compared within that response; raw scores
are never mixed across queries/methods. Lanes are visited in stable round and
subquery order, and issues alternate. Evidence IDs break ties. No preference for
newer legal dates is introduced. Known identity-conflict groups are atomic units.
The policy takes a prefix of this deterministic unit order; it is not an optimizer
that proves maximal legal utility or discovers every semantic conflict/exception.

First try the compact full projection. If it does not fit, count the empty
system/schema/scope skeleton, then binary-search prefixes of whole units. Only
an actually measured fitting candidate can be returned, even if token counts
are not monotone. Default reserve is 512 tokens: effective input budget 15,488
under an explicitly configured 16,000 cap. Default maximum is 12 packing steps,
including candidates rejected by the existing byte cap, and 30 seconds total.
At most 12 packing countTokens calls plus the provider's existing final preflight
count can occur per successful Judge attempt (13 total). Retries are separate
attempts. No extra generation calls, RPM throttling or model changes are added.

If the skeleton or first mandatory atomic unit cannot fit, counting fails/times
out, or packing steps are exhausted, return a classified `JUDGE_PACK_*` error.
Never truncate content, drop warnings, synthesize a verdict or reuse an older
round's carrier. Failure audit events list the current unassessed evidence IDs.

Ordinary omission does not force INSUFFICIENT. The model may conclude full for
an issue on selected sources, while the carrier/public limitations explicitly
exclude an assessment of the full archive. An omitted known conflict blocks full
coverage for associated issues. If any member has no issue association, all
issues are blocked, since irrelevance cannot be inferred. An issue without any
selected association is also blocked. A violating model verdict becomes ERROR
`JUDGE_PACK_SCOPE_VIOLATION`, with an explicit policy rejection in telemetry;
the model label is not silently repaired.

## Carrier and downstream integrity

New native context version: `multi-round-packed-v1`; old `multi-round-v1` and
single-pass carriers still dispatch through their original validators.
The full archive and evidence map are preserved. Judge input contains only the
selected set. The manifest stores request/round/archive binding, ordered selected
IDs, complete omitted partition/reasons, issue mapping, known conflicts, config,
count method/receipts, payload/request digests and a manifest digest.

`restore_packed` validates the archive, reconstructs the versioned policy/unit
order, replays the selection search from stored receipts and recreates the exact
projection/request. It compares the complete carrier and validates output IDs
against selected evidence only. Restore never calls a counter/API. Hashes are
integrity bindings, not signatures or proof that the stored tokenizer receipt
was independently obtained, or that a legal claim is true.

Summary selects only Judge-usable IDs within the projection. Code-owned omission
limitations are reconstructed by the renderer and checked again at Verify intake,
so deleting them and rebuilding display text cannot bypass binding. Verify hashes
the complete new carrier, including manifest, and retains existing draft/version/
citation checks. Claim and citation ID meanings and report schemas are unchanged.
Query refine, canonical-plan lookup and recovery provenance support the new
carrier version without changing Query fact-span/case recovery.

## Offline replay

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -m scripts.replay_judge_context_pack `
  --run 'tmp/summary-judge-online/multi-2e379d66226142828ed63600a5d6e47a' `
  --output 'tmp/context-pack-replay.json'
```

The Python function `replay_run(..., counter=..., count_method=..., config=...)`
accepts an injected async counter. CLI deliberately uses a labelled byte/3
heuristic, not a Gemini tokenizer. Historical provider counts are shown separately.
Offline percentages compare baseline and packed with the same counter; exact
byte savings are separate. No claim of <=16k actual Gemini tokens is made until
the new native request is measured by the corresponding tokenizer/countTokens.
Saved output is only validated for replay; no new legal verdict is synthesized.
The saved real run has two rounds; three-round top-10 coverage is synthetic only.

Remaining limits: packing does not solve an oversized source by splitting it;
prefix selection can omit useful later evidence; Summary still has its independent
token/byte budgets; no semantic quality/live-token validation was run. A request
digest also depends on the prompt/schema/request-builder version: preserve the
v1 implementations when adding future versions rather than silently changing
policy or wire representation for archived packed carriers.

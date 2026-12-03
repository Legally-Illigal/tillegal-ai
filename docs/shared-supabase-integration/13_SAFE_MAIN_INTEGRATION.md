# Safe integration with latest main

Main baseline: bca9522e240587324410fdce2f42515628db974b (#22). Feature baseline: 08f4bb6a1c9dc0a528927f6a77f7e2d14fe1b60f. Common ancestor: 36e15c6. Local backup refs preserve both tips. Integration takes place in a separate worktree; demo evidence is untouched.

| Shared file | Main behavior | Feature behavior | Integrated behavior / regression |
| --- | --- | --- | --- |
| src/core/config.py | Search total 5, Judge additional 2, Verify additional 2 | Judge input 10240, bounded 16000; timeout hierarchy | Both retained; orchestrator profile and shared Supabase tests |
| src/applications/tillegal/runtime_profile.py | Wires separate phase budgets through graph/recovery/CLI | Budgeted provider and per-stage limits; retrieval timeouts | Both retained; consultation profile, orchestrator profile and CLI tests |
| src/applications/tillegal/graphs/multi_round.py | Judge phase stops at min(total, 1 + Judge budget) | Search timeout bounded by remaining workflow time | Both retained; multi-round and recovery workflow tests |

Main recovery.py, Judge prompts/schema/validation, Summary generation/revision, Refine, retries and state/routing are unchanged by integration. Main defaults remain 5/2/2. Main recovery tests cover distinct Judge/Verify counters, unchanged retry budget, retained old snapshot on invalid revision, binding history and shared cancellation/deadline. Feature tests cover exact lookup through multi-round/accumulation, canonical mapping, quote/semantic integrity, reported validity, missing-proof UNKNOWN and 8203-token budget boundary.

No production source conflict edits were needed. Database proposals remain undeployed and require lead review; no database writes or new live LLM calls. Existing live evidence can be replayed, but is not a live validation of this integrated candidate. Clean exported-candidate regression and latest-main baseline results are recorded in the PR after completion.

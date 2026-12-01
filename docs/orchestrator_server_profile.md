# Shared Orchestrator server profile

Baseline: branch `feature/conversation-context`, HEAD `9ad56ed`. The existing
`ConversationService`/`ContextResolver` policy is unchanged: history is bounded,
resolved before the legal workflow, and never treated as legal evidence. Empty
history bypasses resolution; ambiguous context returns clarification.

## One source of defaults

`OrchestratorSettings` in `src/core/config.py` is part of `AppSettings` and uses
`configs/app.yaml` plus the existing loader. Precedence is typed defaults < YAML
< environment < explicit CLI arguments. CLI uses `None` for omitted numeric
arguments so that argparse does not overwrite server configuration.

| Field | Default | Environment variable |
|---|---|---|
| retrieval_mode | bm25 | ORCHESTRATOR_RETRIEVAL_MODE |
| top_k | 10 | ORCHESTRATOR_TOP_K |
| max_search_rounds | 5 | ORCHESTRATOR_MAX_SEARCH_ROUNDS |
| max_judge_searches | 2 | ORCHESTRATOR_MAX_JUDGE_SEARCHES |
| max_judge_retries | 1 | ORCHESTRATOR_MAX_JUDGE_RETRIES |
| max_summary_retries | 1 | ORCHESTRATOR_MAX_SUMMARY_RETRIES |
| no_progress_patience | 2 | ORCHESTRATOR_NO_PROGRESS_PATIENCE |
| max_draft_revisions | 1 | ORCHESTRATOR_MAX_DRAFT_REVISIONS |
| max_post_verify_searches | 2 | ORCHESTRATOR_MAX_POST_VERIFY_SEARCHES |
| max_verify_retries | 1 | ORCHESTRATOR_MAX_VERIFY_RETRIES |
| timeout_seconds | 240 | ORCHESTRATOR_TIMEOUT_SECONDS |
| verify_enabled | true | ORCHESTRATOR_VERIFY_ENABLED |
| expand_verify_context | true | ORCHESTRATOR_EXPAND_VERIFY_CONTEXT |
| check_temporal | true | ORCHESTRATOR_CHECK_TEMPORAL |
| repair_enabled | true | ORCHESTRATOR_REPAIR_ENABLED |
| live_enabled | false | ORCHESTRATOR_LIVE_ENABLED |
| max_inflight | 2 | ORCHESTRATOR_MAX_INFLIGHT |

Booleans in environment accept only true/false (case insensitive). Strict typed
validation rejects wrong booleans/numbers, nonfinite deadlines, out-of-range
budgets, and dependent features without Verify. BM25 is the supported profile
mode; this task does not enable dense/hybrid or change ranking. Search after
Verify consumes the remaining total Search budget; the total cap is five rounds. Judge may request at most two additional rounds
after the initial Search, and Verify may request at most two recovery searches.
Unused Judge rounds do not enlarge the Verify allowance. Recovery Judge evaluation
does not re-enter the ordinary Judge/Search loop. top_k applies per subquery.

## API and CLI composition

`src/applications/tillegal/runtime_profile.py` owns profile-to-graph/recovery
mapping and live composition. Neither services nor routes import CLI scripts.
Both `single_agent` and `multi_agent` map to the same profile. Request fields are
prompt, workflow_mode, history, and optional as_of_date; arbitrary runtime
controls are forbidden (`extra=forbid`). Existing history_used and
used_history_turns come from the actual conversation resolver.

Because the API files were placeholders on this baseline, this change adds a
thin POST `/consultation` adapter and ChatService to consume the profile. Output
contains content/citations plus request/run IDs, date, workflow_status,
verification_status and actual history usage. Native carrier, credentials and
ledger/log paths are not returned. Citation validity remains unknown rather
than being promoted from semantic support. Technical Verify PARTIAL remains
visible in workflow/verification statuses; legal INVALID is not an HTTP outage.
This is an internal service boundary, not an implementation of end-user login.

API live calls require server live_enabled=true and valid provider/retrieval
configuration. With defaults the API returns 503 QA_SERVICE_UNAVAILABLE; it does
not silently substitute fixtures. API resolves missing date to Vietnam today.
The service is owned by FastAPI lifespan, uses the owner ASGI event loop, shares
only the lifespan-owned BM25 retrieval dependency, and builds separate
workflow/provider/Verify ledger per request. Excess requests fail immediately
with 503 QA_SERVICE_BUSY and Retry-After: 1. max_inflight applies per process;
multiple workers multiply it. Shutdown cancels active service tasks and closes
the API-owned PostgREST transport. Providers retain their existing per-call
resource management.

CLI compatibility deliberately differs for feature activation: without explicit
Verify flags, old commands retain no Verify/recovery/temporal, even though the
server profile enables them. `--full-profile` explicitly selects the configured
server features. Existing `--with-verify`, `--repair-mode`,
`--expand-verify-context`, `--check-temporal` keep their meaning. Numeric CLI
arguments override the selected profile. YAML never authorizes CLI live I/O:
`--allow-live` remains required. API live_enabled does not need to be set for an
explicitly authorized CLI live command.

## Offline examples (no keys/database)

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m scripts.run_multiround
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m scripts.run_multiround --full-profile
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m scripts.run_multiround --full-profile --top-k 5
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m pytest tests/unit/test_orchestrator_profile.py tests/integration/test_consultation_profile.py tests/graph/test_conversation_context.py -q
```

Fixture CLI uses only its synthetic question. Tests inject a fake conversation
factory into create_app; no live flag, key, database or model download is needed.
Importing runtime modules or CLI --help does not read .env. The CLI reads its
explicit env file only after --allow-live; the existing app settings entrypoint
continues its existing runtime env-loading behavior.

## Deployment and timeouts

Supply secrets through runtime environment/secret injection using existing
GOOGLE_API_KEY, Supabase settings and model variables. Do not bake .env/secrets
into YAML or Docker images. Set ORCHESTRATOR_LIVE_ENABLED=true only for an
intentionally configured live server. This change does not add deployment
infrastructure. Keep BE/proxy deadlines longer than the AI workflow deadline.

The 240-second deadline covers context resolution plus the whole legal workflow,
without resetting on node changes. It does not change provider I/O timeouts:
Judge/Summary remain 90 seconds each, Verify completion remains 60 seconds,
Query uses its existing model settings. Provider cost/generation safeguards and
ledger ownership are unchanged. A cancelled await prevents late state updates
but does not prove an already running synchronous provider/reader I/O stopped.
In-flight admission bounds active tasks, not all residual provider I/O after a
cancellation. No new provider calls or retry are started to hide that limitation.

No memory/cache, agent logic, retrieval ranking or history policy was changed.
Live acceptance, BE integration, distributed admission and deployment checks are
not claimed by offline tests.

## Consultation HTTP hardening

See `consultation_api_contract.md` for the versioned response/error contract.
POST /consultation now requires the server environment secret AI_SERVICE_TOKEN
and matching X-AI-Service-Token header (or an explicit offline test dependency
override). Workflow technical ERROR is non-2xx; no partial draft is exposed as a
successful answer. The existing shared profile and history behavior are unchanged.


## Inspect Search usage

CLI prints `[Search]` after each completed Search and includes `search_usage` in
terminal output and `telemetry.json`: `initial`, `after_judge`, `after_verify`, `total`.
These count Search rounds, not subqueries or model retries. Verify planning attempts
that produce no executable query are not completed Search rounds. Limits can be
set explicitly with `--max-search-rounds 5 --max-judge-searches 2
--max-post-verify-searches 2`. `--full-profile` enables Verify/recovery.
A real question may stop early; no question guarantees all five rounds.

Offline budget regression (no API/database):

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m pytest tests/graph/test_recovery_workflow.py::test_separate_judge_verify_search_budgets -q
```

Live example (uses configured provider and corpus):

```powershell
& '..\tillegal-ai\.venv\Scripts\python.exe' -B -m scripts.run_multiround --allow-live --full-profile --as-of-date 2026-12-01 --max-search-rounds 5 --max-judge-searches 2 --max-post-verify-searches 2 --question 'Thông tư 22/2009/TT-BTC có hiệu lực từ khi nào, bị thay thế từ khi nào và văn bản nào quy định việc thay thế? Nêu căn cứ cho từng mốc thời gian.'
```

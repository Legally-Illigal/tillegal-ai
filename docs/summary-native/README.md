# Native Judge → Summary integration

Branch: feature/query-search-judge-summary-integration. Base: cba277c.
Judge commits: 32a0df6 (core/adapter), 202a16d (Gemini/stage tracing).
Worktree remains `D:\Trang\TilLegal (Legal AI)\tillegal-judge-native-adapter`:
`git worktree move` to tillegal-query-search-judge-summary failed with Permission
denied on Windows. Git metadata and local .env/.venv/artifacts remain intact.
Branch rename succeeded. No folder recreation or .env modification was performed.

## Python boundary

```python
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import SummaryAgent, FixtureSummaryProvider

# native_judge_result: existing NativeJudgeResult, not Judge output alone.
value = adapt_judge(native_judge_result)
provider = FixtureSummaryProvider({
    "units": [], "limitations": ["Mock replay; không đánh giá ngữ nghĩa."],
    "abstain": True,
})
draft = SummaryAgent(provider).summarize(value)
```

Adapter revalidates Judge input/output, reprojects saved native SearchState through
the pure Judge adapter and compares maps/native context. This does not rerun search.
Question, scope, issue/evidence IDs and trusted date must match. Carrier payload is
detached; no mutation. No revision/Verify input yet: initial draft_version=1 only.

Input v2: schema_version, carrier (adapted + judge_result + telemetry), request_id,
question, query_plan.issues, as_of_date, draft_version, stop_reason,
previous_draft=null, verification_report=null, judge_result (checked identical copy).
Request is bounded to 2 MB by default; model prompt 100 KB including output schema;
output 24000 characters. SummaryLimits retains the old configurable bounds.

Only usable evidence content is passed to model, with Judge issue checks/gaps.
Query associations are retrieval intent, not proof of support. No legacy bundle,
quote renaming, fabricated groups/omissions/locators/article/version. Empty
context_gaps means unavailable context expansion, not complete legal context.

Output keeps answer_draft, claims, citations, draft_version, limitations, status,
request_id/as_of_date/stop_reason/error. Native representation uses schema_version=2:
citations carry content/content_sha256/content_representation instead of pretending
legacy quote/bundle/locator invariants. URLs/source fields are copied by code from
native metadata; document_version_id and exact_citation_verified remain null.
Claims have code-owned C/R IDs, issue_ids, citation_ids and origin=draft. Public
rendering/reference checks run; semantic claim support still requires future Verify.
Issue reports preserve Judge coverage; display_response includes limitations.

SUFFICIENT → draft; INSUFFICIENT + usable → source statements/partial draft or
abstention; partial issues reject application statements. No usable → abstention
without model. Judge ERROR → SUMMARY_JUDGE_ERROR without Summary model. Invalid
carrier/model JSON/IDs/URLs/markers/mapping → ERROR, never legal conclusions.

## Providers / scripts

Gemini Summary subclasses bounded LiveGeminiJudge transport, overriding output_schema
with LLM_OUTPUT_SCHEMA (units/limitations/abstain). Shared wire projection strips
unsupported constraints; Python retains full validation. No fallback/retry. Same
GOOGLE_API_KEY; SUMMARY_GEMINI_MODEL overrides saved Judge telemetry model.
Timeout 90 seconds; synchronous generate cannot be forcibly cancelled.

Run Summary only (new output directory required, no calls to first three stages):

```powershell
Set-Location 'D:\Trang\TilLegal (Legal AI)\tillegal-judge-native-adapter'
& '.\.venv\Scripts\python.exe' scripts/run_live_summary.py `
  --artifacts 'outputs/live-20261128-180301' `
  --judge-dir 'outputs/live-20261128-180301/judge-rerun-20261128-180753' `
  --env-file '.env' --out 'outputs/summary-replay-new'
```

Optional four-agent sequential live script (not LangGraph; may make paid calls):

```powershell
$repo = (Get-Location).Path
& '.\.venv\Scripts\python.exe' scripts/run_live_query_search_judge.py `
  --repo $repo --env-file "$repo\.env" `
  --question 'Công trình nhà ở tại khu vực nguy cơ sạt lở cần lưu ý gì?' `
  --as-of-date '2026-11-28' --out 'outputs/four-agents-new' --with-summary
```

No migration/crawler/database writes. Search is read-only. Scripts refuse existing
output folder. JSON UTF-8. outputs/ is ignored; no live payload is committed.

## Evidence and limitations

One live Summary call succeeded using unchanged successful judge-rerun artifacts:
outputs/summary-live-20261128-native-01; model gemini-3.5-flash-lite;
DRAFT_UNVERIFIED, 3 claims/3 citations. No new Query/Search/Judge calls.
Token usage/money cost not exposed by current transport. No claim that the corpus
belongs to a particular crawl date. No human/legal quality validation or Verify.
Stored live artifacts precede final additive citation-date/limitation formatting;
core/schema/provider logic is the same; no further paid rerun was made.

Full regression: python -m pytest -q → 810 passed in 22.65s (17 new Summary tests).
Includes transport wire schema/safe errors, adapter immutability/identity, unknown
metadata, usable-only payload, error/abstain/partial, ID/URL/marker/mapping rejection,
version/limits/timeout and Query/Search/Judge regression. CLI --help verified for
both scripts. Four-agent live E2E not executed; no quality claim inferred from mocks.

Future orchestrator owner must preserve carrier scope, time/history and model
timeouts, choose routing/budgets and eventual Verify. No LangGraph/state/startup/API,
Verify/Faith-Search/search-loop/retry-controller or crawler/schema/retrieval change.


## Answer with citation basis (2026-12-08)

Prompt `tillegal-summary-native-v2.7-focused-answer` asks Summary to synthesize
usable evidence into direct answers, retain conditions/exceptions, avoid empty
references to unspecified law, and place missing facts in issue-scoped limitations.
It does not add knowledge or lift document-description/partial-coverage constraints.
No additional model call or change to public JSON schemas is introduced.

The final workflow projection now has answer, citation basis, citation verification,
and limitations. Each basis entry preserves the citation ID, stored location and
source URL. Long source excerpts are omitted from the chat body; full text remains
in `citations[].citedText` in the API for citation details. `sourceUrl` remains an
HTTP(S) URL for the FE's existing original-source link. The current FE does not
linkify URLs inside plain content; Markdown/HTML cannot make those clickable
without changing its renderer. This AI-only change does not modify that behavior.
The immutable Summary renderer/snapshots are unchanged for Verify/revision replay.

CLI headings are `Câu trả lời`, `Căn cứ pháp lý viện dẫn`,
`Kết quả kiểm chứng citation`, `Giới hạn`. HTTP and SSE retain the legacy
`Nguồn tham khảo` and `Kết quả kiểm chứng` section delimiters via
`web_compatible=True`, because the existing FE uses these exact labels to separate
answer text from source cards. Citation fields and stream event shapes are unchanged.
Verification prose reflects each actual claim result and never equates supported
content with completeness or eligibility in a particular user's situation.

Only AI files are changed. Existing FE filtering by role, source-card styling,
and BE persistence of citation wrappers are not modified by this change. Missing
cards caused by BE/FE decoding cannot be fixed by having Summary invent links.
Offline contract tests cover the projection, non-mutation and HTTP/SSE citation
parity; they do not prove live model quality or legal correctness.

Offline review validation is recorded in SUMMARY_REVIEW.md. The prompt wording is compacted to preserve the existing input budget. Fixture tests do not establish live model quality. No live API, database migration or push is performed for this review.


### Focused wording update

Prompt v2.7-focused-answer strengthens question-specific wording without lifting
source_statement, partial coverage or document-description constraints. It asks
for direct, non-repetitive subjects and leaves original citations unchanged.
Final display collapses repeated incomplete-condition-list warnings only when
issue scope, named document IDs, year and article references agree. Distinct
scopes, legal identities and extra exception/temporal gaps remain visible.
No source-version precedence or current-law conclusion is inferred by Summary.


### Partial-answer wording (2026-12-09)

Prompt v2.9-partial-answer asks Summary to identify a partial list explicitly,
answer the user's subject first within evidence scope, and avoid repeating the
same rule as explanation. It distinguishes missing evidence from missing user
facts, and does not demand a concrete sample for a general-conditions question.
Document-description/verbatim, application, citation and revision restrictions
remain unchanged. It cannot restore evidence omitted by the final Judge verdict.

The unbound presentation recognizes two observed generic trademark-condition-list
gap templates and merges repeats only with a known or uniquely matching scope.
Distinct scopes, extra exceptions, time/version gaps and unknown-scope ambiguity
remain visible; the bound Summary snapshot is not changed. This does not discard
Judge's procedural gaps or change Query/Judge scope. Offline fixtures validate
contract/display behavior, not live model writing quality.

### Shared condition lead-in in final display

The unbound answer_text projection factors the two observed repeated trademark
condition lead-ins into a single neutral source-scoped heading and separate items.
It applies only to multiple source_statement claims with identical issue lists,
known citation IDs and a draft matching the original claim rendering exactly.
Different scopes, application claims, document-lookup excerpts, additional
qualifiers or an altered draft fall back to the original answer. Bound claim text,
answer_draft, citations, Verify reports and revision snapshots remain unchanged.
This is formatting, not evidence completion or a new legal conclusion.

### Select the answer, not a sequence of source summaries (2026-12-09)

Prompt v2.11-answer-selection explicitly separates the user's requested conclusion
from supporting explanation. The first unit answers that conclusion within scope;
independent claims keep separate units/citations. Definitions, adjacent rights,
procedures and other usable evidence are optional unless needed to answer a real
issue. No issue may be silently dropped. No extra rewrite call or schema change.

Observed run consult-6606b429665f41ecb6d82a63c3de50d0 had SUFFICIENT/full Judge
coverage with no context gaps, but Summary v2.10 emitted four source statements:
registration, rights arising, the protected category, and a lengthy definition.
This is an observed content-selection problem, not evidence missing at intake.

Review future model runs against these criteria, rather than exact wording:
- Registration question: answer mandatory/not mandatory first if evidenced; keep
  the source's rights-arising conditions. Do not infer every photo is protected.
- Multiple explicit questions: address each with its own grounded conclusion.
- Partial conditions: answer supported parts and preserve missing scope; never
  present a partial list as sufficient.
- Document-description/verbatim constraints override paraphrasing guidance.
- A definition appears only if it resolves an ambiguity relevant to the question.

Offline regression tests check contracts, limits, binding and presentation only;
the new prompt's live writing quality has not yet been evaluated.

### Synthesize the analysis, do not stack quotes (2026-12-25)

Prompt v2.12-synthesis keeps every grounding rule of v2.11 (verbatim
constraints, DOCUMENT_DESCRIPTION_ONLY, statement_type, coverage,
issue/evidence mapping) and adds an explicit composition pattern for
analytical questions ("được không?", "ý kiến về việc..."): the first unit
answers directly using the matching legal concept, the next unit maps the
user's real-world facts onto that concept and binds it to the rule, and the
last unit closes with the practical takeaway. Units must form one argument,
not a list of adjacent excerpts.

Two observed v2.11 failure modes are banned:
- repeated mechanical source-attribution lead-ins ("Theo nguồn được cung
  cấp", "Nguồn quy định rằng") opening several units;
- units written as near-verbatim chunk restatements ("Nguồn X nêu rằng: ...")
  where paraphrase is allowed. Verbatim quoting stays reserved for
  definitions, lists, or rules whose numbers/exact wording decide the
  conclusion. Verify still checks every unit against its evidence, so
  faithful paraphrase (conditions, exceptions, numbers, negations intact)
  passes the same semantic verification.

Observed run consult-e29384ff8e85481087bedff67b86bb06 (music-notation
patentability question) emitted three quote-stacked units with identical
attribution lead-ins despite grounded evidence (Điều 58 Luật 50/2005,
TT 30/2003, NĐ 17/2023).

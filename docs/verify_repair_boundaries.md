# Verify recovery proposal boundaries (7B)

Policy is pure: propose_recovery(report) returns REVISE_DRAFT, SEARCH_MORE,
REPAIR_SOURCE, RETRY_VERIFY or STOP with exact targets/reason codes. Caller must
validate the report/binding first. Nonretryable integrity/auth/schema errors stop;
only completed rate-limit/service-unavailable attempts are retryable. Timeout is
not retried because an existing sync operation may still be running.

Source unavailability must be explicit in a bound report, e.g. a configured reader
reports VERIFY_SOURCE_UNAVAILABLE. A URL string alone, missing authority/version
metadata or unverified user facts cannot trigger generic source repair/Search.
Concrete semantic missing conditions may propose Search; unknown legal gates alone
stop. Missing applicability/user facts stop rather than manufacturing facts.

VerifySearchPlanner accepts Verify feedback directly (not a forged Judge result),
uses existing Query/Search plan contracts and normalizes/de-duplicates actual query
history. The graph revalidates injected planner outputs, canonical context and
issue associations before executing any Search. No planner executes Search itself.

Faith-Search stays inside agents/verify/faith_search.py. find_replacement consumes
already-budgeted Search results and an original bound snapshot. It validates the
old failure/citation, candidate carrier and source context. Candidate must match
stored source document, snapshot and structural locators; unknown identity/location
is unresolved. The original citation remains intact. No URL fetch/hidden service
is performed. Candidate acceptance requires a separate bound COMPLETE report with
VERIFIED claims and all current proof gates intact. Current source authority,
legal-version and temporal resolvers remain unavailable, so this implementation
cannot manufacture a successful VERIFIED replacement from native chunks alone.

Graph supports a single citation candidate per source-repair operation; multiple
unavailable citations stop as an unsupported capability before Search. The live
reader currently does not independently establish URL reachability. A bounded
reader explicitly reporting unavailability must be injected to use that route.

Tests use synthetic fixtures and actual report validators, not legal proofs.
Dependency: uncommitted 7A report_validation/attempt ownership safety changes are
kept outside these commits; clean-checkout independence is not claimed.

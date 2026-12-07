"""Versioned, bounded Judge projection. Archive and source text are never edited.

Counts are receipts from an injected async counter, not proofs of source truth.
Restore validates deterministic decisions/digests without calling that counter.
"""

import asyncio
from copy import deepcopy
from dataclasses import asdict, dataclass
from hashlib import sha256

from .adapter import AdaptedJudgeInput
from .agent import judge_messages
from .schemas import OUTPUT_SCHEMA, JudgeError, validate_input
from .support import canonical_json

SCHEMA_VERSION = "multi-round-packed-v1"
POLICY_VERSION = "issue-round-robin-atomic-conflicts-v1"


class PackingError(JudgeError):
    def __init__(self, code, diagnostic=None):
        super().__init__(code)
        self.diagnostic = diagnostic or {}


def digest(value):
    return sha256(canonical_json(value)).hexdigest()


@dataclass(frozen=True)
class PackingConfig:
    max_input_tokens: int = 16000
    reserve_tokens: int = 512
    max_counts: int = 12
    timeout_seconds: float = 30.0

    def __post_init__(self):
        if (
            type(self.max_input_tokens) is not int
            or not 128 <= self.max_input_tokens <= 16000
            or type(self.reserve_tokens) is not int
            or not 0 <= self.reserve_tokens < self.max_input_tokens
            or type(self.max_counts) is not int
            or not 2 <= self.max_counts <= 32
            or type(self.timeout_seconds) not in (int, float)
            or not 0 < self.timeout_seconds <= 120
        ):
            raise PackingError("JUDGE_PACK_CONFIGURATION_ERROR")


def request_for(messages, profile):
    """The same pure native request builder used by the generation provider."""
    from src.framework.llm.providers.gemini_budgeted import build_request

    if set(profile) != {"model", "max_output_tokens"}:
        raise PackingError("JUDGE_PACK_REQUEST_PROFILE_INVALID")
    if not isinstance(profile["model"], str) or not profile["model"].strip():
        raise PackingError("JUDGE_PACK_REQUEST_PROFILE_INVALID")
    if type(profile["max_output_tokens"]) is not int or not 128 <= profile["max_output_tokens"] <= 4096:
        raise PackingError("JUDGE_PACK_REQUEST_PROFILE_INVALID")
    return build_request(
        system=messages[0]["content"],
        user=messages[1]["content"],
        schema=OUTPUT_SCHEMA,
        max_output_tokens=profile["max_output_tokens"],
    )


def _associations(adapted):
    return {
        eid: sorted({i for o in entry["occurrences"] for i in o["issue_ids"]})
        for eid, entry in adapted.evidence_map.items()
    }


def selection_units(adapted):
    """Round-robin issues and retrieval lanes; rank compared within one response only.

    Raw scores are deliberately not compared across queries/methods. The native
    response rank already orders comparable results. Stable round/subquery/eid
    breaks ties, without favouring newer law or newer search rounds.
    """
    ids = sorted(adapted.evidence_map)
    groups = []
    used = set()
    for conflict in adapted.native_context["aggregate"]["diagnostics"]:
        members = sorted(conflict["evidence_ids"])
        groups.append(members)
        used.update(members)
    groups.extend([eid] for eid in ids if eid not in used)
    by_id = {eid: tuple(group) for group in groups for eid in group}
    lanes = {}
    for eid, entry in adapted.evidence_map.items():
        for o in entry["occurrences"]:
            # A lane is a single ranked response, never a mix of raw scores.
            key = (o["round_index"], o["subquery_index"], o["retrieval_method"], o["score_kind"])
            for iid in o["issue_ids"]:
                lanes.setdefault((iid, key), []).append((o["rank"], eid))
    issue_queues = {}
    for iid in adapted.issue_map:
        queues = [sorted(set(values)) for (issue, _), values in sorted(lanes.items()) if issue == iid]
        queue = []
        while any(queues):
            for lane in queues:
                if lane:
                    queue.append(lane.pop(0)[1])
        issue_queues[iid] = queue
    order, seen = [], set()
    while any(issue_queues.values()):
        for queue in issue_queues.values():
            while queue and by_id[queue[0]] in seen:
                queue.pop(0)
            if queue:
                unit = by_id[queue.pop(0)]
                order.append(list(unit))
                seen.add(unit)
    for group in sorted(groups):
        if tuple(group) not in seen:
            order.append(group)
            seen.add(tuple(group))
    return order


def project_context(adapted, selected_ids):
    """Pure projection + scope manifest. All original metadata stays in carrier.

    Native evidence fields are retained byte-for-byte; only redundant link
    occurrences and opaque request-ID history are compacted. Query text history
    remains intact for repeat detection and retrieval-intent context.
    """
    selected_ids = list(selected_ids)
    all_ids = set(adapted.evidence_map)
    if len(set(selected_ids)) != len(selected_ids) or not set(selected_ids) <= all_ids:
        raise PackingError("JUDGE_PACK_SELECTION_INVALID")
    associations = _associations(adapted)
    chosen = set(selected_ids)
    omitted = sorted(all_ids - chosen)
    conflicts = []
    blocked = set()
    for c in adapted.native_context["aggregate"]["diagnostics"]:
        members = sorted(c["evidence_ids"])
        retained = chosen.intersection(members)
        if retained and retained != set(members):
            raise PackingError("JUDGE_PACK_CONFLICT_SPLIT")
        issues = sorted({i for eid in members for i in associations[eid]})
        unmapped = [eid for eid in members if not associations[eid]]
        status = "KEPT" if retained else "OMITTED_UNRESOLVED"
        if not retained:
            blocked.update(adapted.issue_map if unmapped else (issues or adapted.issue_map))
        conflicts.append(
            {"evidence_ids": members, "issue_ids": issues, "unmapped_evidence_ids": unmapped, "status": status}
        )
    mapping = [
        {"issue_id": iid, "evidence_ids": [eid for eid in selected_ids if iid in associations[eid]]}
        for iid in adapted.issue_map
    ]
    unrepresented = [m["issue_id"] for m in mapping if not m["evidence_ids"]]
    blocked.update(unrepresented)
    scope = {
        "policy_version": POLICY_VERSION,
        "archive_evidence_count": len(all_ids),
        "omitted": [{"evidence_id": eid, "reason": "CONTEXT_BUDGET"} for eid in omitted],
        "issue_selected": mapping,
        "conflicts": conflicts,
        "blocked_full_issue_ids": sorted(blocked),
        "unrepresented_issue_ids": unrepresented,
        "assessment_scope": "SELECTED_EVIDENCE_ONLY_NOT_ENTIRE_ARCHIVE",
    }
    value = deepcopy(adapted.judge_input)
    evidence = {e["evidence_id"]: e for e in value["evidence"]}
    value["evidence"] = [evidence[eid] for eid in selected_ids]
    for item in value["evidence"]:
        snapshot = adapted.evidence_map[item["evidence_id"]]["native"].get("source_snapshot_id")
        if snapshot is not None:
            item["source_snapshot_id"] = snapshot  # storage snapshot, not verified legal-version proof
    value["query_history"] = []  # opaque native request IDs, fully retained in archive
    native = value["context"]["native_search"]
    native["links"] = [
        {
            "evidence_id": eid,
            "query": adapted.evidence_map[eid]["occurrences"][0]["query"],
            "subquery_index": adapted.evidence_map[eid]["occurrences"][0]["subquery_index"],
            "issue_ids": associations[eid],
        }
        for eid in selected_ids
    ]
    value["context"]["packing_scope"] = scope
    if omitted:
        native["warnings"] = list(dict.fromkeys(native["warnings"] + ["JUDGE_CONTEXT_PARTIALLY_SELECTED"]))
    return validate_input(value), scope


def _candidate(adapted, units, prefix, profile):
    ids = [eid for unit in units[:prefix] for eid in unit]
    value, scope = project_context(adapted, ids)
    messages = judge_messages(value)
    request = request_for(messages, profile)
    return ids, value, scope, request


def finalize_projection(adapted, units, prefix, profile, config, trace, method):
    """Pure carrier construction; measured metadata is outside the model payload."""
    ids, value, scope, request = _candidate(adapted, units, prefix, profile)
    record = next((r for r in reversed(trace) if r["prefix"] == prefix), None)
    if record is None or record["request_digest"] != digest(request):
        raise PackingError("JUDGE_PACK_MEASUREMENT_MISSING")
    manifest = {
        "schema_version": "judge-context-manifest-v1",
        "policy_version": POLICY_VERSION,
        "request_id": value["request_id"],
        "round": value["search_rounds_completed"],
        "archive_digest": digest(adapted.native_context["aggregate"]),
        "selected_evidence_ids": ids,
        "omitted_evidence_ids": scope["omitted"],
        "issue_selected": scope["issue_selected"],
        "conflicts": scope["conflicts"],
        "config": asdict(config),
        "selection_prefix": prefix,
        "actual_input_tokens": record["tokens"],
        "count_method": method,
        "count_trace": deepcopy(trace),
        "payload_digest": digest(value),
        "request_digest": digest(request),
        "request_profile": deepcopy(profile),
    }
    manifest["manifest_digest"] = digest(manifest)
    native = {
        "schema_version": SCHEMA_VERSION,
        "aggregate": deepcopy(adapted.native_context["aggregate"]),
        "manifest": manifest,
    }
    return AdaptedJudgeInput(value, deepcopy(adapted.issue_map), deepcopy(adapted.evidence_map), native), request


class ContextPacker:
    """Async counter(request, *, model) -> positive int; no generation calls.

    Try compact full context first. Otherwise count the empty skeleton, then
    binary-search a stable prefix of atomic units. Counts need not be monotone
    for safety: only an actually measured fitting candidate can be returned.
    This policy does not claim globally maximal evidence utility.
    """

    def __init__(self, counter, *, profile, config=None, count_method="injected-counter"):
        self.counter, self.profile = counter, deepcopy(profile)
        self.config = config or PackingConfig()
        if not isinstance(count_method, str) or not count_method.strip() or len(count_method) > 128:
            raise PackingError("JUDGE_PACK_CONFIGURATION_ERROR")
        self.count_method = count_method

    async def pack(self, adapted):
        try:
            async with asyncio.timeout(self.config.timeout_seconds):
                return await self._pack(adapted)
        except TimeoutError:
            raise PackingError("JUDGE_PACK_COUNTER_TIMEOUT") from None

    async def _pack(self, adapted):
        units = selection_units(adapted)
        trace = []
        effective = self.config.max_input_tokens - self.config.reserve_tokens

        async def fits(prefix):
            if len(trace) >= self.config.max_counts:
                raise PackingError("JUDGE_PACK_COUNT_BUDGET_EXHAUSTED", {"count_calls": len(trace)})
            try:
                _, _, _, request = _candidate(adapted, units, prefix, self.profile)
            except JudgeError as exc:
                if exc.code == "JUDGE_INPUT_LIMIT":
                    trace.append({"prefix": prefix, "tokens": None, "request_digest": None})
                    return False
                raise
            try:
                tokens = await self.counter(deepcopy(request), model=self.profile["model"])
            except (TimeoutError, asyncio.CancelledError):
                raise
            except Exception:
                raise PackingError("JUDGE_PACK_COUNTER_ERROR") from None
            if type(tokens) is not int or tokens <= 0:
                raise PackingError("JUDGE_PACK_COUNTER_INVALID")
            trace.append({"prefix": prefix, "tokens": tokens, "request_digest": digest(request)})
            return tokens <= effective

        if await fits(len(units)):
            return finalize_projection(adapted, units, len(units), self.profile, self.config, trace, self.count_method)
        if not await fits(0):
            raise PackingError("JUDGE_PACK_SYSTEM_SCOPE_TOO_LARGE", {"count_calls": len(trace)})
        lo, hi = 0, len(units) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if await fits(mid):
                lo = mid
            else:
                hi = mid - 1
        if units and not lo:
            raise PackingError("JUDGE_PACK_ATOMIC_UNIT_TOO_LARGE", {"count_calls": len(trace)})
        return finalize_projection(adapted, units, lo, self.profile, self.config, trace, self.count_method)


def restore_packed(state):
    """Rebuild selection, source binding, scope, requests and the search trace offline.

    Receipts/digests detect changes; they are not signed attestations that a
    particular tokenizer ran. Source sufficiency is never inferred from counts.
    """
    from .multiround import adapt_rounds

    if set(state) != {"schema_version", "aggregate", "manifest"} or state["schema_version"] != SCHEMA_VERSION:
        raise PackingError("JUDGE_PACK_MANIFEST_INVALID")
    m = state["manifest"]
    config = PackingConfig(**m["config"])
    base = adapt_rounds(state["aggregate"], for_packing=True)
    units = selection_units(base)
    prefix = m["selection_prefix"]
    if type(prefix) is not int or not 0 <= prefix <= len(units) or (units and prefix == 0):
        raise PackingError("JUDGE_PACK_MANIFEST_INVALID")
    trace = m["count_trace"]
    if not isinstance(trace, list) or not 1 <= len(trace) <= config.max_counts:
        raise PackingError("JUDGE_PACK_MANIFEST_INVALID")
    effective = config.max_input_tokens - config.reserve_tokens
    for r in trace:
        if set(r) != {"prefix", "tokens", "request_digest"}:
            raise PackingError("JUDGE_PACK_MANIFEST_INVALID")
        if type(r["prefix"]) is not int or not 0 <= r["prefix"] <= len(units):
            raise PackingError("JUDGE_PACK_MANIFEST_INVALID")
        try:
            _, _, _, request = _candidate(base, units, r["prefix"], m["request_profile"])
        except JudgeError as exc:
            if exc.code != "JUDGE_INPUT_LIMIT" or r["tokens"] is not None or r["request_digest"] is not None:
                raise PackingError("JUDGE_PACK_MANIFEST_INVALID") from None
            continue
        if type(r["tokens"]) is not int or r["tokens"] <= 0:
            raise PackingError("JUDGE_PACK_MANIFEST_INVALID")
        if r["request_digest"] != digest(request):
            raise PackingError("JUDGE_PACK_REQUEST_DIGEST_MISMATCH")
    # Replay the deterministic search using recorded measurements (never an API).
    index = 0

    def recorded_fits(expected_prefix):
        nonlocal index
        if index >= len(trace) or trace[index]["prefix"] != expected_prefix:
            raise PackingError("JUDGE_PACK_SEARCH_TRACE_INVALID")
        entry = trace[index]
        index += 1
        return type(entry["tokens"]) is int and entry["tokens"] <= effective

    if recorded_fits(len(units)):
        expected_prefix = len(units)
    else:
        if not recorded_fits(0):
            raise PackingError("JUDGE_PACK_SEARCH_TRACE_INVALID")
        lo, hi = 0, len(units) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if recorded_fits(mid):
                lo = mid
            else:
                hi = mid - 1
        expected_prefix = lo
    if prefix != expected_prefix or index != len(trace):
        raise PackingError("JUDGE_PACK_SEARCH_TRACE_INVALID")
    if m["actual_input_tokens"] > config.max_input_tokens - config.reserve_tokens:
        raise PackingError("JUDGE_PACK_MANIFEST_OVER_BUDGET")
    rebuilt, _ = finalize_projection(base, units, prefix, m["request_profile"], config, trace, m["count_method"])
    if canonical_json(rebuilt.native_context) != canonical_json(state):
        raise PackingError("JUDGE_PACK_MANIFEST_INVALID")
    return rebuilt


def validate_scope_output(result, value):
    scope = value.get("context", {}).get("packing_scope")
    if not scope or result["status"] == "ERROR":
        return
    blocked = set(scope["blocked_full_issue_ids"])
    if any(c["coverage"] == "full" and c["issue_id"] in blocked for c in result["issue_checks"]):
        raise JudgeError("JUDGE_PACK_SCOPE_VIOLATION")

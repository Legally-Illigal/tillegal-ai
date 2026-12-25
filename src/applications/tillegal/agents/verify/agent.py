"""Complete synchronous native Verify flow. Providers/readers are explicit dependencies."""

import threading
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from time import perf_counter
from uuid import uuid4

from src.framework.llm.attempt_scope import verification_attempt_scope

from .adapter import bind_native, canonical_plan
from .context import ContextBuilder, check, initial_dimensions
from .contracts import ClaimReport, VerificationReport, VerifyError, VerifyLimits
from .decision import aggregate, combine_dimensions, content_supported, decide
from .semantic import SemanticVerifier

# Claim-level model-output defects that persist after the semantic retry. They degrade
# the claim to UNVERIFIED instead of failing the whole verification run.
_MODEL_OUTPUT_CODES = frozenset(
    {
        "VERIFY_INVALID_SEMANTIC_OUTPUT",
        "VERIFY_SEMANTIC_SHAPE",
        "VERIFY_SEMANTIC_PAIR_COVERAGE",
        "VERIFY_SEMANTIC_ID_SET",
        "VERIFY_SEMANTIC_GAP_LIMIT",
        "VERIFY_QUOTE_NOT_FOUND",
        "VERIFY_QUOTE_AMBIGUOUS",
        "VERIFY_QUOTE_WRONG_CONTEXT",
    }
)


@dataclass
class _VerifyRunState:
    """Shared sequential-state counters; calls is atomic, errors update in claim order."""

    calls: int = 0
    consecutive_errors: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def reserve_call(self) -> int:
        with self.lock:
            self.calls += 1
            return self.calls


@dataclass
class _ClaimEval:
    """Result of one claim evaluation; ordering is restored by the collecting loop."""

    report: ClaimReport
    contexts: tuple
    claim_errors: list
    failed: bool


class VerifyAgent:
    def __init__(
        self,
        verifier: SemanticVerifier | None = None,
        *,
        context_builder: ContextBuilder | None = None,
        limits: VerifyLimits | None = None,
        mode: str = "offline",
        max_concurrency: int = 1,
    ):
        self.limits = limits or VerifyLimits()
        self.context_builder = context_builder or ContextBuilder(limits=self.limits)
        self.verifier = verifier
        self.mode = mode
        self.max_concurrency = max_concurrency
        if mode not in {"offline", "fixture", "live"}:
            raise VerifyError("VERIFY_INVALID_MODE")
        if type(max_concurrency) is not int or not 1 <= max_concurrency <= 16:
            raise VerifyError("VERIFY_CONCURRENCY_INVALID")
        if mode == "live":
            from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion
            from src.framework.llm.providers.viettel_adapter import ViettelStructuredCompletion

            if getattr(verifier, "mode", None) != "live" or not isinstance(
                getattr(verifier, "completion", None), (BudgetedGeminiCompletion, ViettelStructuredCompletion)
            ):
                raise VerifyError("VERIFY_LIVE_PROVIDER_REQUIRED_NO_FIXTURE_PROOFS")
            if self.context_builder.reader is not None:
                from src.integrations.database.repositories.verify_read_repository import VerifyReadRepository

                if not isinstance(self.context_builder.reader, VerifyReadRepository):
                    raise VerifyError("VERIFY_LIVE_READER_REQUIRED_NO_FIXTURE_PROOFS")
        elif getattr(verifier, "mode", None) == "live":
            raise VerifyError("VERIFY_EXPLICIT_LIVE_MODE_REQUIRED")
        elif mode == "offline" and verifier is not None:
            raise VerifyError("VERIFY_EXPLICIT_FIXTURE_MODE_REQUIRED")

    def verify(self, summary, carrier=None) -> dict:
        started = perf_counter()
        binding = {}
        state = _VerifyRunState()
        verification_id = uuid4().hex
        execution = {"mode": self.mode, "attempt_count": 0, "verification_id": verification_id}
        try:
            bound = bind_native(summary, carrier)
            binding = bound.binding()
            original = bound.summary()
        except VerifyError as exc:
            return self._report(
                binding, "ERROR", None, (), (), ({"code": exc.code, "stage": "intake"},), execution, started
            )
        if original["status"] in {"ERROR", "ABSTAINED_UNVERIFIED"}:
            state = "ERROR" if original["status"] == "ERROR" else "SKIPPED"
            upstream = ({"code": "VERIFY_UPSTREAM_SUMMARY_ERROR", "stage": "intake"},) if state == "ERROR" else ()
            return self._report(binding, state, None, (), (), upstream, execution, started)
        citations = {c["citation_id"]: c for c in original["citations"]}
        ledger = getattr(getattr(self.verifier, "completion", None), "budget", None)
        reports, manifest, errors = [], [], []
        if self.max_concurrency > 1 and len(original["claims"]) > 1:
            self._evaluate_claims_concurrent(
                original["claims"],
                citations=citations,
                bound=bound,
                original=original,
                verification_id=verification_id,
                started=started,
                state=state,
                reports=reports,
                manifest=manifest,
                errors=errors,
            )
        else:
            for index, claim in enumerate(original["claims"]):
                self._absorb(
                    self._evaluate_claim(
                        claim,
                        index,
                        citations=citations,
                        bound=bound,
                        original=original,
                        verification_id=verification_id,
                        started=started,
                        state=state,
                    ),
                    reports,
                    manifest,
                    errors,
                    state,
                )
        try:
            bound.recheck()
        except VerifyError as exc:
            return self._report(
                binding, "ERROR", None, (), (), ({"code": exc.code, "stage": "report"},), execution, started
            )
        execution["attempt_count"] = (
            sum(
                1
                for entry in ledger.entries()
                if entry.get("verification_id") == verification_id and entry.get("request_id") == original["request_id"]
            )
            if ledger
            else 0
        )
        execution["semantic_invocations"] = state.calls
        statuses = [r.verification_status for r in reports]
        return self._report(
            binding,
            "PARTIAL" if errors else "COMPLETE",
            aggregate(statuses),
            tuple(reports),
            tuple(manifest),
            tuple(errors),
            execution,
            started,
        )

    @staticmethod
    def _report(binding, state, status, claims, contexts, errors, execution, started):
        execution = {**execution, "latency_seconds": round(perf_counter() - started, 3)}
        return VerificationReport(
            binding=binding,
            run_status=state,
            overall_status=status,
            claim_reports=claims,
            context_manifest=contexts,
            errors=errors,
            execution=execution,
        ).model_dump(mode="json")

    def _evaluate_claim(
        self,
        claim,
        index,
        *,
        citations,
        bound,
        original,
        verification_id,
        started,
        state: _VerifyRunState,
    ) -> _ClaimEval:
        """One bounded claim evaluation; mirrors the sequential semantics exactly."""
        selected = [deepcopy(citations[r]) for r in claim["citation_ids"]]
        pairs = {
            r["citation_id"]: {
                "original_citation": r,
                "dimensions": initial_dimensions(claim),
                "semantic": None,
                "attribution_quality": "UNKNOWN",
                "verification_status": None,
            }
            for r in selected
        }
        contexts = ()
        joint = None
        claim_errors = []
        meta = {"execution_state": "NOT_EVALUATED", "attempt_count": 0}
        failed = False
        try:
            if getattr(self, "cancel_check", None) is not None:
                self.cancel_check()
            with state.lock:
                calls_now, consecutive_now = state.calls, state.consecutive_errors
            if index >= self.limits.max_claims or calls_now >= self.limits.max_calls:
                raise VerifyError("VERIFY_BUDGET_EXHAUSTED")
            if consecutive_now >= 2:
                raise VerifyError("VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS")
            if perf_counter() - started >= self.limits.draft_timeout_seconds:
                raise VerifyError("VERIFY_DRAFT_DEADLINE")
            contexts, pairs, context_errors = self.context_builder.build(deepcopy(claim), deepcopy(selected))
            claim_errors.extend(context_errors)
            if not contexts:
                raise VerifyError("VERIFY_SOURCE_CONTENT_MISSING")
            confirmed_invalid = any(p["dimensions"]["source_identity"].outcome == "FAIL" for p in pairs.values())
            if confirmed_invalid:
                meta["reason_code"] = "SEMANTIC_SKIPPED_CONFIRMED_CITATION_DEFECT"
            else:
                if self.verifier is None:
                    raise VerifyError("VERIFY_SEMANTIC_NOT_CONFIGURED")
                remaining = self.limits.draft_timeout_seconds - (perf_counter() - started)
                if remaining < getattr(self.verifier, "timeout_seconds", 0):
                    raise VerifyError("VERIFY_DRAFT_DEADLINE")
                if getattr(self, "cancel_check", None) is not None:
                    self.cancel_check()
                state.calls = state.reserve_call()
                semantic_claim = deepcopy(claim)
                if claim.get("statement_type") == "application":
                    plan = canonical_plan(bound.carrier())
                    facts = plan.get("facts", [])
                    valid = [
                        f for f in facts if f["text"] == f["source_quote"] and f["source_quote"] in plan["original"]
                    ]
                    semantic_claim["supplied_facts"] = [
                        {**f, "source": "user_supplied", "independently_verified": False} for f in valid
                    ]
                    semantic_claim["supplied_facts_omitted"] = len(facts) - len(valid)
                    meta["user_supplied_fact_count"] = len(valid)
                    meta["ungrounded_fact_count"] = len(facts) - len(valid)
                with verification_attempt_scope(original["request_id"], verification_id, claim["claim_id"]):
                    assessments, joint, provider_meta = self.verifier.assess(
                        semantic_claim, deepcopy(selected), contexts
                    )
                meta.update(provider_meta, execution_state="COMPLETE")
                complete_support_seen = False
                for rid in pairs:
                    assessment = assessments[rid]
                    pairs[rid]["semantic"] = assessment
                    if assessment.label == "SUPPORTED":
                        quality = "REDUNDANT" if complete_support_seen else "SUPPORTING"
                        complete_support_seen = True
                    elif assessment.label == "PARTIALLY_SUPPORTED":
                        quality = "COMPLEMENTARY"
                    elif assessment.label == "NOT_SUPPORTED":
                        quality = "UNRELATED"
                    else:
                        quality = "UNKNOWN"
                    pairs[rid]["attribution_quality"] = quality
        except (VerifyError, TimeoutError) as exc:
            code = getattr(exc, "code", "VERIFY_MODEL_TIMEOUT")
            # Model-output inconsistencies that persist after the semantic retry degrade
            # the claim to UNVERIFIED (disclosed in meta) instead of failing the run.
            if code in _MODEL_OUTPUT_CODES:
                meta["execution_state"] = "ERROR"
                meta["reason_code"] = code
            else:
                claim_errors.append({"code": code, "stage": "verify", "claim_id": claim["claim_id"]})
                meta["execution_state"] = (
                    "SKIPPED" if code == "VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS" else "ERROR"
                )
                failed = True
        except Exception:
            # Boundary prevents disappearing claims; safe internal diagnostic, no raw exception/credentials.
            claim_errors.append({"code": "VERIFY_INTERNAL_ERROR", "stage": "verify", "claim_id": claim["claim_id"]})
            meta["execution_state"] = "ERROR"
            failed = True
        ledger = self._ledger()
        if ledger is not None:
            owned = [
                entry
                for entry in ledger.entries()
                if entry.get("verification_id") == verification_id
                and entry.get("request_id") == original["request_id"]
                and entry.get("claim_id") == claim["claim_id"]
            ]
            meta["attempt_count"] = len(owned)
            meta["attempt_ids"] = [entry["attempt"] for entry in owned]
            if owned:
                entry = owned[-1]
                meta.update(
                    requested_model=entry["model"],
                    returned_model=entry.get("returned_model"),
                    usage=entry.get("usage"),
                    estimated_cost_usd=entry.get("estimated_cost_usd"),
                    latency_seconds=entry.get("latency_seconds"),
                )
        technical = bool(claim_errors)
        if technical and meta["execution_state"] != "SKIPPED":
            meta["execution_state"] = "ERROR"
        for rid, pair in pairs.items():
            pair["dimensions"]["execution"] = check(
                "ERROR" if technical else "PASS", "EXECUTION_ERROR" if technical else "POLICY_STEPS_COMPLETED"
            )
            pair["verification_status"] = decide(pair["dimensions"], pair["semantic"], execution_error=technical)
            # Preserve identity without repeating full text; exact text remains bound and in contexts.
            pair["original_citation"] = {
                k: v
                for k, v in pair["original_citation"].items()
                if k
                in {
                    "citation_id",
                    "evidence_id",
                    "document_id",
                    "chunk_id",
                    "document_version_id",
                    "content_sha256",
                    "title",
                    "source_url",
                }
            }
        dimensions = combine_dimensions(pairs)
        invalid = any(p["verification_status"] == "INVALID" for p in pairs.values())
        status = decide(
            dimensions,
            joint,
            confirmed_invalid=invalid,
            execution_error=technical,
            attribution_uncertain=any(p["attribution_quality"] in {"UNRELATED", "UNKNOWN"} for p in pairs.values()),
        )
        report = ClaimReport(
            claim_id=claim["claim_id"],
            original_text=claim["text"],
            original_citation_ids=tuple(claim["citation_ids"]),
            pairs=pairs,
            joint=joint if len(selected) > 1 else None,
            joint_derived_from_citation_id=selected[0]["citation_id"] if len(selected) == 1 else None,
            content_supported=content_supported(joint),
            dimensions=dimensions,
            verification_status=status,
            execution=meta,
            errors=tuple(claim_errors),
        )
        return _ClaimEval(report=report, contexts=contexts, claim_errors=claim_errors, failed=failed)

    def _ledger(self):
        return getattr(getattr(self.verifier, "completion", None), "budget", None)

    @staticmethod
    def _absorb(evaluation: _ClaimEval, reports, manifest, errors, state: _VerifyRunState) -> None:
        """Collect one evaluation in claim order; sequential error semantics preserved."""
        with state.lock:
            state.consecutive_errors = 0 if not evaluation.failed else state.consecutive_errors + 1
        reports.append(evaluation.report)
        manifest.extend(evaluation.contexts)
        errors.extend(evaluation.claim_errors)

    def _evaluate_claims_concurrent(
        self,
        claims,
        *,
        citations,
        bound,
        original,
        verification_id,
        started,
        state: _VerifyRunState,
        reports,
        manifest,
        errors,
    ) -> None:
        """Bounded thread pool; results are absorbed in claim order, not completion order."""
        workers = min(self.max_concurrency, len(claims))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="verify-claim") as pool:
            futures = [
                (
                    index,
                    claim,
                    pool.submit(
                        self._evaluate_claim,
                        claim,
                        index,
                        citations=citations,
                        bound=bound,
                        original=original,
                        verification_id=verification_id,
                        started=started,
                        state=state,
                    ),
                )
                for index, claim in enumerate(claims)
            ]
            for index, claim, future in futures:
                try:
                    evaluation = future.result()
                except Exception:
                    # Submit failures must not drop the claim from the report.
                    internal = {"code": "VERIFY_INTERNAL_ERROR", "stage": "verify", "claim_id": claim["claim_id"]}
                    evaluation = _ClaimEval(
                        report=ClaimReport(
                            claim_id=claim["claim_id"],
                            original_text=claim["text"],
                            original_citation_ids=tuple(claim["citation_ids"]),
                            pairs={},
                            joint=None,
                            joint_derived_from_citation_id=None,
                            content_supported=False,
                            dimensions={},
                            verification_status="ERROR",
                            execution={"execution_state": "ERROR", "attempt_count": 0},
                            errors=(internal,),
                        ),
                        contexts=(),
                        claim_errors=[internal],
                        failed=True,
                    )
                self._absorb(evaluation, reports, manifest, errors, state)

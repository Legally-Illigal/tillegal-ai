"""Opt-in dual-scope Verify. Accumulated context never upgrades citation attribution."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import copy, deepcopy
from dataclasses import asdict, replace
from time import perf_counter
from typing import Literal
from uuid import uuid4

from pydantic import Field

from src.framework.llm.attempt_scope import verification_attempt_scope

from .adapter import bind_native, canonical_plan, restore_carrier
from .agent import VerifyAgent
from .context import ContextBuilder
from .context_pack import (
    ContextPack,
    ExpansionConfig,
    build_context_pack,
    claim_contexts,
    context_binding,
    selection_complete,
    validate_context_pack,
)
from .contracts import SemanticAssessment, StrictModel, VerificationReport, VerifyError
from .decision import content_supported
from .report_validation import assessment, require


class ExpandedClaim(StrictModel):
    claim_id: str
    status: Literal["COMPLETE", "NOT_EVALUATED", "ERROR"]
    reason_code: str
    pairs: dict[str, SemanticAssessment] = Field(default_factory=dict)
    joint: SemanticAssessment | None = None
    content_supported: bool | None = None
    context_selection_complete: bool
    execution: dict
    errors: tuple[dict, ...] = ()


class ExpandedReport(VerificationReport):
    schema_version: Literal["verify-expanded-v1"] = "verify-expanded-v1"
    cited_report: dict
    context_pack: ContextPack
    expanded_claim_reports: tuple[ExpandedClaim, ...]


class IdentityReader:
    """Use the configured bounded reader for identity only; never mix its extra text into citation-only scope."""

    def __init__(self, reader):
        self.reader = reader

    def resolve(self, citations):
        return {rid: {**value, "blocks": []} for rid, value in self.reader.resolve(citations).items()}


class AccumulatedVerifyAgent(VerifyAgent):
    def __init__(self, *args, expansion_config=None, **kwargs):
        super().__init__(*args, **kwargs)  # keep live provider/reader safeguards
        self.expansion_config = ExpansionConfig.model_validate(expansion_config if expansion_config is not None else {})

    def prepare_context(self, summary, carrier):
        config = self.expansion_config.model_copy(
            update={
                "max_semantic_calls": min(self.expansion_config.max_semantic_calls, self.limits.max_calls),
                "max_context_chars": min(self.expansion_config.max_context_chars, self.limits.max_context_chars),
                "max_claims": min(self.expansion_config.max_claims, self.limits.max_claims),
                "max_citations": min(self.expansion_config.max_citations, self.limits.max_citations),
            }
        )
        return build_context_pack(summary, asdict(carrier) if not isinstance(carrier, dict) else carrier, config=config)

    def verify(self, summary, carrier=None, *, context_pack=None):
        start = perf_counter()
        raw = asdict(carrier) if not isinstance(carrier, dict) else deepcopy(carrier)
        pack = (
            self.prepare_context(summary, carrier)
            if context_pack is None
            else validate_context_pack(summary, raw, context_pack)
        )
        expected_config = self.prepare_context(summary, carrier).config if context_pack is not None else pack.config
        require(pack.config == expected_config, "VERIFY_CONTEXT_CONFIG_MISMATCH")
        summary = bind_native(summary, restore_carrier(raw)).summary()
        base = copy(self)
        reader = self.context_builder.reader
        base.context_builder = ContextBuilder(IdentityReader(reader) if reader is not None else None, self.limits)
        remaining = self.limits.draft_timeout_seconds - (perf_counter() - start)
        if remaining <= 0:
            raise TimeoutError("VERIFY_EXPANSION_DEADLINE")
        base.limits = replace(
            self.limits,
            draft_timeout_seconds=remaining,
            max_calls=pack.config.max_semantic_calls,
            max_context_chars=pack.config.max_context_chars,
            max_claims=pack.config.max_claims,
            max_citations=pack.config.max_citations,
        )
        base.context_builder.limits = base.limits
        cited = VerifyAgent.verify(base, summary, restore_carrier(raw))
        refs = {c["citation_id"]: c for c in summary["citations"]}
        cited_calls = cited["execution"].get("semantic_invocations", 0)
        expanded_id = "expanded-" + uuid4().hex
        # Pre-pass (no provider I/O): assign skip reasons and the call budget exactly
        # as the sequential policy does, then evaluate the assigned prefix concurrently.
        plans, skip_results = [], {}
        calls = 0
        for index, claim in enumerate(summary["claims"]):
            contexts = self.context_builder.build_accumulated(claim, pack)
            selected = [deepcopy(refs[r]) for r in claim["citation_ids"]]
            expanded = [c for c in contexts if c.origin == "expanded"]
            scoped = [x for x in pack.candidates if x.claim_id == claim["claim_id"]]
            complete = selection_complete(pack, claim["claim_id"])
            reason, status, pairs, joint, errors = "EXPANDED_CONTEXT_EVALUATED", "COMPLETE", {}, None, []
            if cited["run_status"] in {"ERROR", "SKIPPED", "PARTIAL"}:
                reason = "UPSTREAM_CITED_VERIFY_INCOMPLETE"
            elif not expanded:
                reason = (
                    "CONTEXT_SELECTION_CAP"
                    if any(x.classification == "ELIGIBLE_EXPANSION" for x in scoped)
                    else "RELATION_UNPROVEN"
                    if any(x.classification == "UNKNOWN_RELATION" for x in scoped)
                    else "NO_ELIGIBLE_CONTEXT"
                )
            elif index >= pack.config.max_claims or calls + cited_calls >= pack.config.max_semantic_calls:
                reason = "VERIFY_EXPANSION_CALL_BUDGET"
            elif any(
                c["dimensions"]["source_identity"]["outcome"] == "FAIL"
                for c in cited["claim_reports"]
                if c["claim_id"] == claim["claim_id"]
            ):
                reason = "CITED_SOURCE_IDENTITY_DEFECT"
            if reason == "VERIFY_EXPANSION_CALL_BUDGET":
                errors.append({"code": reason, "stage": "expanded_context", "claim_id": claim["claim_id"]})
            if reason != "EXPANDED_CONTEXT_EVALUATED":
                status = "NOT_EVALUATED"
                skip_results[index] = (reason, status, pairs, joint, errors, contexts, complete)
            else:
                calls += 1
                plans.append((index, claim, contexts, selected, complete))
        results = {}
        if plans and self.max_concurrency > 1 and len(plans) > 1:
            with ThreadPoolExecutor(
                max_workers=min(self.max_concurrency, len(plans)), thread_name_prefix="verify-expanded"
            ) as pool:
                futures = {
                    index: pool.submit(
                        self._evaluate_expanded_claim,
                        claim,
                        index,
                        contexts=contexts,
                        selected=selected,
                        complete=complete,
                        summary=summary,
                        raw=raw,
                        expanded_id=expanded_id,
                        start=start,
                    )
                    for index, claim, contexts, selected, complete in plans
                }
                for index in sorted(futures):
                    results[index] = futures[index].result()
        else:
            for index, claim, contexts, selected, complete in plans:
                results[index] = self._evaluate_expanded_claim(
                    claim,
                    index,
                    contexts=contexts,
                    selected=selected,
                    complete=complete,
                    summary=summary,
                    raw=raw,
                    expanded_id=expanded_id,
                    start=start,
                )
        reports, expanded_manifest = [], []
        for index, claim in enumerate(summary["claims"]):
            if index in skip_results:
                reason, status, pairs, joint, errors, contexts, complete = skip_results[index]
                meta = {
                    "request_id": summary["request_id"],
                    "verification_id": expanded_id,
                    "claim_id": claim["claim_id"],
                    "semantic_invocations": 0,
                    "attempt_count": 0,
                    "attempt_ids": [],
                }
            else:
                report, contexts = results[index]
                reports.append(report)
                if report.execution["semantic_invocations"]:
                    expanded_manifest.extend(contexts)
                continue
            ledger = getattr(getattr(self.verifier, "completion", None), "budget", None)
            if ledger is not None:
                owned = [
                    e
                    for e in ledger.entries()
                    if e.get("request_id") == summary["request_id"]
                    and e.get("verification_id") == expanded_id
                    and e.get("claim_id") == claim["claim_id"]
                ]
                meta.update(attempt_count=len(owned), attempt_ids=[e["attempt"] for e in owned])
            reports.append(
                ExpandedClaim(
                    claim_id=claim["claim_id"],
                    status=status,
                    reason_code=reason,
                    pairs=pairs,
                    joint=joint,
                    content_supported=content_supported(joint) if complete else None,
                    context_selection_complete=complete,
                    execution=meta,
                    errors=tuple(errors),
                )
            )
        evaluated_calls = sum(r.execution["semantic_invocations"] for r in reports)
        all_errors = [*cited["errors"], *[e for r in reports for e in r.errors]]
        run_status = (
            cited["run_status"]
            if cited["run_status"] in {"ERROR", "SKIPPED"}
            else "PARTIAL"
            if all_errors
            else "COMPLETE"
        )
        execution = {
            "mode": self.mode,
            "verification_id": "context-" + uuid4().hex,
            "cited_verification_id": cited["execution"]["verification_id"],
            "expanded_verification_id": expanded_id,
            "attempt_count": cited["execution"]["attempt_count"] + sum(r.execution["attempt_count"] for r in reports),
            "semantic_invocations": cited_calls + evaluated_calls,
            "expanded_semantic_invocations": evaluated_calls,
            "latency_seconds": round(perf_counter() - start, 3),
        }
        document = {
            **cited,
            "schema_version": "verify-expanded-v1",
            "binding": context_binding(pack),
            "run_status": run_status,
            "errors": all_errors,
            "execution": execution,
            "context_manifest": [*cited["context_manifest"], *[c.model_dump(mode="json") for c in expanded_manifest]],
            "cited_report": cited,
            "context_pack": pack.model_dump(mode="json"),
            "expanded_claim_reports": [r.model_dump(mode="json") for r in reports],
        }
        result = ExpandedReport.model_validate_json(json.dumps(document)).model_dump(mode="json")
        validate_expanded_report(summary, raw, result, expected_context_pack=pack)
        return result

    def _evaluate_expanded_claim(
        self,
        claim,
        index,
        *,
        contexts,
        selected,
        complete,
        summary,
        raw,
        expanded_id,
        start,
    ):
        """One expanded-context provider evaluation; mirrors the sequential try-block exactly."""
        reason, status, pairs, joint = "EXPANDED_CONTEXT_EVALUATED", "COMPLETE", {}, None
        errors = []
        meta = {
            "request_id": summary["request_id"],
            "verification_id": expanded_id,
            "claim_id": claim["claim_id"],
            "semantic_invocations": 0,
            "attempt_count": 0,
            "attempt_ids": [],
        }
        try:
            if getattr(self, "cancel_check", None) is not None:
                self.cancel_check()
            remaining = self.limits.draft_timeout_seconds - (perf_counter() - start)
            if remaining <= 0 or remaining < getattr(self.verifier, "timeout_seconds", 0):
                raise VerifyError("VERIFY_EXPANSION_DEADLINE")
            scoped_claim = deepcopy(claim)
            scoped_claim["assessment_scope"] = "ACCUMULATED_EXPANDED_CONTEXT"
            if claim.get("statement_type") == "application":
                plan = canonical_plan(raw)
                facts = plan.get("facts", [])
                valid = [
                    f for f in facts if f["text"] == f["source_quote"] and f["source_quote"] in plan["original"]
                ]
                scoped_claim["supplied_facts"] = [
                    {**f, "source": "user_supplied", "independently_verified": False} for f in valid
                ]
                scoped_claim["supplied_facts_omitted"] = len(facts) - len(valid)
            meta["semantic_invocations"] = 1
            with verification_attempt_scope(summary["request_id"], expanded_id, claim["claim_id"]):
                pairs, joint, provider_meta = self.verifier.assess(scoped_claim, selected, contexts)
            if getattr(self, "cancel_check", None) is not None:
                self.cancel_check()
            if perf_counter() - start >= self.limits.draft_timeout_seconds:
                raise VerifyError("VERIFY_EXPANSION_DEADLINE")
            meta["provider"] = {
                k: deepcopy(provider_meta[k])
                for k in (
                    "provider_mode",
                    "requested_model",
                    "returned_model",
                    "usage",
                    "estimated_cost_usd",
                    "latency_ms",
                )
                if k in provider_meta
            }
        except Exception as error:
            code = getattr(
                error,
                "code",
                "VERIFY_EXPANSION_TIMEOUT" if isinstance(error, TimeoutError) else "VERIFY_EXPANSION_ERROR",
            )
            if not isinstance(code, str) or not code.replace("_", "").isalnum() or len(code) > 100:
                code = "VERIFY_EXPANSION_ERROR"
            errors.append({"code": code, "stage": "expanded_context", "claim_id": claim["claim_id"]})
            status, reason = "ERROR", code
            pairs, joint = {}, None
        ledger = getattr(getattr(self.verifier, "completion", None), "budget", None)
        if ledger is not None:
            owned = [
                e
                for e in ledger.entries()
                if e.get("request_id") == summary["request_id"]
                and e.get("verification_id") == expanded_id
                and e.get("claim_id") == claim["claim_id"]
            ]
            meta.update(attempt_count=len(owned), attempt_ids=[e["attempt"] for e in owned])
        report = ExpandedClaim(
            claim_id=claim["claim_id"],
            status=status,
            reason_code=reason,
            pairs=pairs,
            joint=joint,
            content_supported=content_supported(joint) if complete else None,
            context_selection_complete=complete,
            execution=meta,
            errors=tuple(errors),
        )
        return report, contexts


def validate_expanded_report(summary, carrier, value, *, expected_context_pack=None):
    from .integration import check_report

    parsed = ExpandedReport.model_validate_json(json.dumps(value))
    cited = parsed.cited_report
    require(cited.get("schema_version") == "verify-v1", "VERIFY_CITED_SCOPE_VERSION")
    check_report(summary, carrier, cited)
    pack = validate_context_pack(summary, carrier, parsed.context_pack)
    if expected_context_pack is not None:
        expected = validate_context_pack(summary, carrier, expected_context_pack)
        require(context_binding(expected) == context_binding(pack), "VERIFY_EXPECTED_CONTEXT_CHANGED")
    require(value["binding"] == context_binding(pack), "VERIFY_CONTEXT_BINDING_MISMATCH")
    for key in ("overall_status", "claim_reports", "coverage", "whole_response_verified", "unreviewed_text_paths"):
        require(value[key] == cited[key], "VERIFY_CITATION_ATTRIBUTION_CHANGED")
    require(
        [r.claim_id for r in parsed.expanded_claim_reports] == [c["claim_id"] for c in summary["claims"]],
        "VERIFY_EXPANDED_CLAIM_COVERAGE",
    )
    require(all(c["origin"] == "cited" for c in cited["context_manifest"]), "VERIFY_CITED_SCOPE_CONTAINS_EXPANSION")
    for context in cited["context_manifest"]:
        require(
            any(
                context["claim_id"] == c.claim_id
                and context["evidence_id"] == c.evidence_id
                and context["original_citation_ids"] == list(c.original_citation_ids)
                and context["text"] == c.text
                and context["sha256"] == c.sha256
                for c in pack.cited_contexts
            ),
            "VERIFY_CITED_CONTEXT_DIFFERS_FROM_PACK",
        )
    require(
        value["execution"]["cited_verification_id"] == cited["execution"]["verification_id"],
        "VERIFY_CITED_ATTEMPT_OWNER",
    )
    manifest, attempts, calls = list(cited["context_manifest"]), [], 0
    for index, (claim, entry) in enumerate(zip(summary["claims"], parsed.expanded_claim_reports)):
        previous_calls = calls
        contexts = claim_contexts(pack, claim["claim_id"])
        require(
            entry.context_selection_complete == selection_complete(pack, claim["claim_id"]),
            "VERIFY_CONTEXT_CAP_CHANGED",
        )
        require(
            entry.execution["request_id"] == summary["request_id"]
            and entry.execution["claim_id"] == claim["claim_id"]
            and entry.execution["verification_id"] == value["execution"]["expanded_verification_id"],
            "VERIFY_EXPANDED_ATTEMPT_OWNER",
        )
        require(
            entry.execution["attempt_count"] == len(entry.execution["attempt_ids"]), "VERIFY_EXPANDED_ATTEMPT_COUNT"
        )
        attempts.extend(entry.execution["attempt_ids"])
        calls += entry.execution["semantic_invocations"]
        require(
            type(entry.execution["semantic_invocations"]) is int and entry.execution["semantic_invocations"] in {0, 1},
            "VERIFY_EXPANDED_INVOCATIONS",
        )
        expanded = [c for c in contexts if c.origin == "expanded"]
        scoped = [x for x in pack.candidates if x.claim_id == claim["claim_id"]]
        expected_reason = "EXPANDED_CONTEXT_EVALUATED"
        if cited["run_status"] in {"ERROR", "SKIPPED", "PARTIAL"}:
            expected_reason = "UPSTREAM_CITED_VERIFY_INCOMPLETE"
        elif not expanded:
            expected_reason = (
                "CONTEXT_SELECTION_CAP"
                if any(x.classification == "ELIGIBLE_EXPANSION" for x in scoped)
                else "RELATION_UNPROVEN"
                if any(x.classification == "UNKNOWN_RELATION" for x in scoped)
                else "NO_ELIGIBLE_CONTEXT"
            )
        elif (
            index >= pack.config.max_claims
            or previous_calls + cited["execution"].get("semantic_invocations", 0) >= pack.config.max_semantic_calls
        ):
            expected_reason = "VERIFY_EXPANSION_CALL_BUDGET"
        elif any(
            c["dimensions"]["source_identity"]["outcome"] == "FAIL"
            for c in cited["claim_reports"]
            if c["claim_id"] == claim["claim_id"]
        ):
            expected_reason = "CITED_SOURCE_IDENTITY_DEFECT"
        if entry.status == "NOT_EVALUATED":
            require(
                expected_reason != "EXPANDED_CONTEXT_EVALUATED" and entry.reason_code == expected_reason,
                "VERIFY_EXPANDED_SKIP_POLICY",
            )
        else:
            require(expected_reason == "EXPANDED_CONTEXT_EVALUATED", "VERIFY_EXPANDED_EVALUATION_POLICY")
        if entry.status == "COMPLETE":
            require(
                not entry.errors
                and entry.reason_code == "EXPANDED_CONTEXT_EVALUATED"
                and entry.execution["semantic_invocations"] == 1,
                "VERIFY_EXPANDED_STATUS",
            )
            require(any(c.origin == "expanded" for c in contexts), "VERIFY_EXPANDED_CONTEXT_MISSING")
            require(set(entry.pairs) == set(claim["citation_ids"]), "VERIFY_EXPANDED_PAIR_COVERAGE")
            for rid, item in entry.pairs.items():
                assessment(item.model_dump(mode="json"), contexts, rid)
            joint = assessment(entry.joint.model_dump(mode="json") if entry.joint else None, contexts)
            require(joint is not None, "VERIFY_EXPANDED_JOINT_MISSING")
            if len(claim["citation_ids"]) == 1:
                require(joint == entry.pairs[claim["citation_ids"][0]], "VERIFY_EXPANDED_SINGLE_JOINT")
            require(
                entry.content_supported == (content_supported(joint) if entry.context_selection_complete else None),
                "VERIFY_EXPANDED_SUPPORT_CHANGED",
            )
            original = next(c for c in cited["claim_reports"] if c["claim_id"] == claim["claim_id"])
            if entry.content_supported is True and original["content_supported"] is not True:
                require(
                    any(
                        q.context_id in {c.context_id for c in contexts if c.origin == "expanded"} for q in joint.quotes
                    ),
                    "VERIFY_NEW_SUPPORT_NEEDS_EXPANDED_QUOTE",
                )
        else:
            require(
                not entry.pairs and entry.joint is None and entry.content_supported is None,
                "VERIFY_UNEVALUATED_ASSESSMENT",
            )
            if entry.status == "ERROR":
                require(bool(entry.errors), "VERIFY_EXPANDED_ERROR_MISSING")
            else:
                expected_errors = (
                    ({"code": entry.reason_code, "stage": "expanded_context", "claim_id": claim["claim_id"]},)
                    if entry.reason_code == "VERIFY_EXPANSION_CALL_BUDGET"
                    else ()
                )
                require(
                    entry.errors == expected_errors and entry.execution["semantic_invocations"] == 0,
                    "VERIFY_UNEVALUATED_ATTEMPT",
                )
        if entry.execution["semantic_invocations"]:
            manifest.extend(c.model_dump(mode="json") for c in contexts)
    errors = [*cited["errors"], *[e for r in value["expanded_claim_reports"] for e in r["errors"]]]
    require(
        calls + cited["execution"].get("semantic_invocations", 0) <= pack.config.max_semantic_calls,
        "VERIFY_EXPANDED_CALL_BUDGET",
    )
    require(value["execution"]["expanded_semantic_invocations"] == calls, "VERIFY_EXPANDED_CALL_COUNT")
    require(len(attempts) == len(set(attempts)), "VERIFY_EXPANDED_ATTEMPT_DUPLICATE")
    require(value["context_manifest"] == manifest, "VERIFY_EXPANDED_MANIFEST_CHANGED")
    require(value["errors"] == errors, "VERIFY_EXPANDED_ERRORS_CHANGED")
    expected_status = (
        cited["run_status"] if cited["run_status"] in {"ERROR", "SKIPPED"} else "PARTIAL" if errors else "COMPLETE"
    )
    require(value["run_status"] == expected_status, "VERIFY_EXPANDED_RUN_STATUS")
    require(
        value["execution"]["semantic_invocations"] == cited["execution"].get("semantic_invocations", 0) + calls,
        "VERIFY_EXPANDED_CALL_COUNT",
    )
    require(
        value["execution"]["attempt_count"] == cited["execution"]["attempt_count"] + len(attempts),
        "VERIFY_EXPANDED_LEDGER_COUNT",
    )
    return context_binding(pack)

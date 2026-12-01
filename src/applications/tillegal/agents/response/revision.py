"""Bound one-call draft revision; no retrieval, graph routing or report rewriting."""

import json
import re
from copy import deepcopy
from time import perf_counter
from uuid import uuid4

from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.judge.support import strict_json
from src.applications.tillegal.agents.verify.integration import check_report

from .adapter import adapt_judge, collect_limitations, select_context
from .agent import SummaryAgent, check_provider_schema
from .prompts import summary_messages
from .renderer import render_draft
from .revision_projection import revision_feedback
from .schemas import SummaryError, SummaryLimits, validate_input, validate_llm_output


def units(summary):
    refs = {c["citation_id"]: c["evidence_id"] for c in summary["citations"]}
    return [
        {
            "text": c["text"],
            "issue_ids": c["issue_ids"],
            "evidence_ids": [refs[r] for r in c["citation_ids"]],
            **({"statement_type": c["statement_type"]} if "statement_type" in c else {}),
        }
        for c in summary["claims"]
    ]


def signature(unit):
    return json.dumps(unit, ensure_ascii=False, sort_keys=True)


def revise(agent: SummaryAgent, previous, carrier, report, targets):
    """All revision IDs are version-namespaced; even retained units get new IDs.

    Non-target units must remain exact (text, issues, cited evidence, statement type).
    A candidate is never accepted as verified; caller must Verify the new binding.
    """
    started = perf_counter()
    telemetry = {"provider_calls": 0}
    try:
        previous, report, raw = deepcopy(previous), deepcopy(report), deepcopy(carrier)
        check_report(previous, raw, report)
        ids = [c["claim_id"] for c in previous["claims"]]
        if not targets or len(set(targets)) != len(targets) or not set(targets) <= set(ids):
            raise SummaryError("REVISION_TARGETS_INVALID")
        affected = {
            c["claim_id"]
            for c in report["claim_reports"]
            if c["verification_status"] in {"INVALID", "INSUFFICIENT_EVIDENCE"} or c["content_supported"] is False
        }
        if not set(targets) <= affected:
            raise SummaryError("REVISION_TARGET_NOT_INDICATED")
        value = adapt_judge(
            restore_judge_carrier(raw), stop_reason=previous["stop_reason"], draft_version=previous["draft_version"] + 1
        )
        value.update(previous_draft=previous, verification_report=report)
        limits = getattr(agent, "limits", SummaryLimits())
        value, projected = validate_input(value, limits)
        selected, context, gaps = select_context(value, projected)
        # Full binding validation above always receives the original report.
        model_value = {**value, "verification_report": revision_feedback(previous, raw, report, selected, targets)}
        messages = summary_messages(model_value, selected, context, limits)
        messages[0]["content"] += (
            "\nREVISION_TARGET_CLAIM_IDS="
            + json.dumps(targets)
            + "\nChỉ sửa/loại các claims được chỉ định; giữ nguyên từng unit khác và căn cứ của nó. "
            "Trả toàn bộ units cuối cùng; không thêm nội dung ngoài phạm vi bản nháp."
        )
        from src.applications.tillegal.agents.judge.support import canonical_json

        if len(canonical_json(messages)) > limits.max_input_bytes:
            raise SummaryError("REVISION_INPUT_LIMIT")
        check_provider_schema(agent.provider)
        telemetry["provider_calls"] = 1
        from src.framework.llm.attempt_scope import verification_attempt_scope

        operation_id = "revision-" + uuid4().hex
        telemetry.update(request_id=value["request_id"], operation_id=operation_id, target_claim_ids=list(targets))
        with verification_attempt_scope(value["request_id"], operation_id, "__draft_revision__"):
            text = agent.provider.generate(deepcopy(messages))
        if isinstance(getattr(text, "metadata", None), dict):
            telemetry["provider"] = agent._metadata(text.metadata)
        if not isinstance(text, str) or len(text) > limits.max_output_chars:
            raise SummaryError("REVISION_OUTPUT_LIMIT")
        output = validate_llm_output(strict_json(text), value, [e["evidence_id"] for e in selected], gaps)
        old = units(previous)
        remaining = [signature(u) for u in output["units"]]
        for claim, unit in zip(previous["claims"], old):
            if claim["claim_id"] not in targets:
                key = signature(unit)
                if key not in remaining:
                    raise SummaryError("REVISION_UNTARGETED_CHANGE")
                remaining.remove(key)
        target_issues = {i for c in previous["claims"] if c["claim_id"] in targets for i in c["issue_ids"]}
        if any(not set(json.loads(key)["issue_ids"]) <= target_issues for key in remaining):
            raise SummaryError("REVISION_OUTSIDE_TARGET_SCOPE")

        def meaning(unit):
            return signature(
                {**unit, "issue_ids": sorted(unit["issue_ids"]), "evidence_ids": sorted(unit["evidence_ids"])}
            )

        if sorted(map(meaning, output["units"])) == sorted(map(meaning, old)):
            return {"status": "NO_CHANGE", "draft": None, "reason_code": "REVISION_NO_CHANGE", "telemetry": telemetry}
        draft = render_draft(value, output, collect_limitations(value, selected), gaps)
        return {
            "status": "READY",
            "draft": draft,
            "reason_code": "REVISION_CANDIDATE",
            "telemetry": telemetry,
            "audit": {
                "previous_version": previous["draft_version"],
                "target_claim_ids": list(targets),
                "id_policy": "ALL_IDS_NAMESPACED_BY_VERSION",
            },
        }
    except Exception as error:
        metadata = getattr(error, "metadata", {})
        if isinstance(metadata, dict) and isinstance(metadata.get("preflight"), dict):
            telemetry["provider"] = {"preflight": deepcopy(metadata["preflight"])}
        code = getattr(error, "code", "REVISION_INVALID")
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,80}", code):
            code = "REVISION_INVALID"
        return {
            "status": "ERROR",
            "draft": None,
            "reason_code": code,
            "telemetry": telemetry,
        }
    finally:
        telemetry["latency_ms"] = round((perf_counter() - started) * 1000, 3)

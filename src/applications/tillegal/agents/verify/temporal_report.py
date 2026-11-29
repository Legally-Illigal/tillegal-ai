"""Versioned temporal projection. Original semantic report remains independently bound."""

import json
from copy import deepcopy
from dataclasses import asdict
from typing import Literal

from .adapter import bind_native, restore_carrier
from .agent import VerifyAgent
from .binding import canonical_bytes
from .contracts import Check, VerificationReport, VerifyError
from .decision import aggregate, combine_dimensions, decide
from .expanded import AccumulatedVerifyAgent, ExpandedReport
from .temporal import TemporalAssessment, assess_bound, temporal_binding


class TemporalReport(VerificationReport):
    schema_version: Literal["verify-temporal-v1"] = "verify-temporal-v1"
    base_report: dict
    temporal_assessments: tuple[TemporalAssessment, ...]


class ExpandedTemporalReport(ExpandedReport):
    schema_version: Literal["verify-temporal-v1"] = "verify-temporal-v1"
    base_report: dict
    temporal_assessments: tuple[TemporalAssessment, ...]


def project_report(base, assessments):
    result = deepcopy(base)
    by_key = {(a.target.claim_id, a.target.citation_id): a for a in assessments}
    for claim in result["claim_reports"]:
        technical = bool(claim["errors"])
        for rid, pair in claim["pairs"].items():
            pair["dimensions"]["temporal_validity"] = by_key[(claim["claim_id"], rid)].temporal_validity.model_dump(
                mode="json"
            )
            dims = {k: Check.model_validate_json(json.dumps(v)) for k, v in pair["dimensions"].items()}
            semantic = None
            if pair["semantic"]:
                from .contracts import SemanticAssessment

                semantic = SemanticAssessment.model_validate_json(json.dumps(pair["semantic"]))
            pair["verification_status"] = decide(dims, semantic, execution_error=technical)
        dimensions = combine_dimensions(
            {
                r: {"dimensions": {k: Check.model_validate_json(json.dumps(v)) for k, v in p["dimensions"].items()}}
                for r, p in claim["pairs"].items()
            }
        )
        claim["dimensions"] = {k: v.model_dump(mode="json") for k, v in dimensions.items()}
        # Only temporal failure adds a confirmed defect; other base decisions stay intact.
        if dimensions["temporal_validity"].outcome == "FAIL":
            claim["verification_status"] = "INVALID"
    result["overall_status"] = aggregate([c["verification_status"] for c in result["claim_reports"]])
    return result


def attach_temporal(summary, carrier, base, *, resolver=None, now=None):
    assessments = assess_bound(summary, carrier, resolver=resolver, now=now)
    values = [a.model_dump(mode="json") for a in assessments]
    projection = project_report(base, assessments)
    value = {
        **projection,
        "schema_version": "verify-temporal-v1",
        "binding": temporal_binding(base["binding"], values),
        "base_report": deepcopy(base),
        "temporal_assessments": values,
    }
    schema = ExpandedTemporalReport if base["schema_version"] == "verify-expanded-v1" else TemporalReport
    return schema.model_validate_json(json.dumps(value)).model_dump(mode="json")


def validate_temporal_report(summary, carrier, report, *, resolver=None, now=None, context_pack=None):
    from .integration import check_report

    if len(canonical_bytes(report)) > 4000000:
        raise VerifyError("TEMPORAL_REPORT_SIZE_LIMIT")
    base = report.get("base_report", {})
    if base.get("schema_version") not in {"verify-v1", "verify-expanded-v1"}:
        raise VerifyError("TEMPORAL_BASE_VERSION_UNSUPPORTED")
    check_report(summary, carrier, base, context_pack=context_pack)
    expected = attach_temporal(summary, carrier, base, resolver=resolver, now=now)
    if report != expected:
        raise VerifyError("TEMPORAL_REPORT_OR_TRUST_MISMATCH")
    return expected["binding"]


class TemporalMixin:
    def __init__(self, *args, temporal_resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        # No production resolver has been implemented/audited. Do not permit fixture
        # proofs in live execution; metadata comparison still works in live mode.
        if self.mode == "live" and temporal_resolver is not None:
            raise VerifyError("TEMPORAL_LIVE_RESOLVER_NOT_IMPLEMENTED")
        self.temporal_resolver = temporal_resolver

    def verify(self, summary, carrier=None, **kwargs):
        base = super().verify(summary, carrier, **kwargs)
        if base["run_status"] in {"ERROR", "SKIPPED"}:
            return base
        if getattr(self, "cancel_check", None):
            self.cancel_check()
        raw = deepcopy(carrier) if isinstance(carrier, dict) else asdict(carrier)
        original = bind_native(summary, restore_carrier(raw)).summary()
        result = attach_temporal(original, raw, base, resolver=self.temporal_resolver)
        if getattr(self, "cancel_check", None):
            self.cancel_check()
        return result


class TemporalVerifyAgent(TemporalMixin, VerifyAgent):
    """Opt-in temporal assessment; default VerifyAgent remains unchanged."""


class TemporalAccumulatedVerifyAgent(TemporalMixin, AccumulatedVerifyAgent):
    """Same temporal policy over the unchanged dual-scope semantic report."""


def display_temporal(report):
    labels = {
        "BEFORE": "trước ngày hiệu lực được báo",
        "AFTER": "sau ngày kết thúc được báo",
        "WITHIN_REPORTED_INTERVAL": "trong khoảng ngày được báo",
        "UNKNOWN": "chưa đủ ngày để đối chiếu",
        "CONFLICT": "metadata ngày/trạng thái mâu thuẫn",
    }
    lines = ["Đối chiếu hiệu lực theo ngày yêu cầu:"]
    for a in report["temporal_assessments"]:
        state = a["temporal_validity"]["outcome"]
        detail = (
            "đã xác nhận hiệu lực trong phạm vi đoạn trích"
            if state == "PASS"
            else (
                "chứng cứ xác nhận ngoài thời gian hiệu lực của đoạn trích"
                if state == "FAIL"
                else "chưa có chứng cứ đủ để xác nhận hiệu lực"
            )
        )
        lines.append(
            f"• {a['target']['claim_id']}/{a['target']['citation_id']}: {labels[a['metadata_comparison']]}; {detail}."
        )
    lines.append("• Phiên bản sửa đổi/thay thế/bãi bỏ chưa được resolver này xác nhận.")
    return "\n".join(lines)

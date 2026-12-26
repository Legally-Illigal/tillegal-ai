"""Validate native carrier and rebuild code-owned renderer projections before binding."""

from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date
from hashlib import sha256

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.renderer import render_draft
from src.applications.tillegal.agents.response.schemas import validate_llm_output, validate_public_output

from .binding import digest, snapshot_bytes, strict_loads
from .contracts import VerifyError

BASE_KEYS = {
    "schema_version",
    "request_id",
    "as_of_date",
    "stop_reason",
    "status",
    "draft_version",
    "answer_draft",
    "claims",
    "citations",
    "limitations",
    "error",
}


@dataclass(frozen=True)
class BoundInput:
    summary_bytes: bytes
    carrier_bytes: bytes | None
    summary_sha256: str
    carrier_sha256: str | None

    def summary(self) -> dict:
        return strict_loads(self.summary_bytes)

    def carrier(self) -> dict | None:
        return strict_loads(self.carrier_bytes) if self.carrier_bytes is not None else None

    def recheck(self) -> None:
        if digest(self.summary(), "summary") != self.summary_sha256 or (
            self.carrier_bytes is not None and digest(self.carrier(), "carrier") != self.carrier_sha256
        ):
            raise VerifyError("VERIFY_BINDING_CHANGED")

    def binding(self) -> dict:
        s = self.summary()
        return {
            "request_id": s.get("request_id"),
            "draft_version": s.get("draft_version"),
            "as_of_date": s.get("as_of_date"),
            "summary_schema_version": s.get("schema_version"),
            "draft_sha256": self.summary_sha256,
            "carrier_sha256": self.carrier_sha256,
            "policy_id": "tillegal-verify-strict",
            "policy_version": "1",
            "codec_version": "typed-v1",
        }


def restore_carrier(value: dict) -> NativeJudgeResult:
    if type(value) is not dict or set(value) != {"adapted", "judge_result", "telemetry"}:
        raise VerifyError("VERIFY_INVALID_CARRIER")
    try:
        return restore_judge_carrier(value)
    except (ValueError, KeyError, TypeError):
        raise VerifyError("VERIFY_INVALID_CARRIER") from None


def bind_native(summary, carrier: NativeJudgeResult | None) -> BoundInput:
    try:
        summary = strict_loads(summary) if isinstance(summary, (str, bytes)) else strict_loads(snapshot_bytes(summary))
        if type(summary) is not dict:
            raise VerifyError("VERIFY_INVALID_SUMMARY")
        status = summary.get("status")
        expected_keys = BASE_KEYS if status == "ERROR" else BASE_KEYS | {"issue_reports", "display_response"}
        if set(summary) != expected_keys or summary.get("schema_version") not in {"2", "3"}:
            raise VerifyError("VERIFY_SUMMARY_VARIANT")
        validate_public_output(summary)
        if status == "ERROR":
            if summary["claims"] or summary["citations"] or not isinstance(summary["error"], dict):
                raise VerifyError("VERIFY_UPSTREAM_ERROR_SHAPE")
        else:
            if (
                summary["error"] is not None
                or type(summary["draft_version"]) is not int
                or not 1 <= summary["draft_version"] <= 32
            ):
                raise VerifyError("VERIFY_DRAFT_VERSION")
            date.fromisoformat(summary["as_of_date"])
        if carrier is None and status == "DRAFT_UNVERIFIED":
            raise VerifyError("VERIFY_CARRIER_REQUIRED")
        carrier_raw = None
        if carrier is not None:
            if type(carrier) is not NativeJudgeResult:
                raise VerifyError("VERIFY_INVALID_CARRIER")
            carrier_raw = snapshot_bytes(asdict(carrier))
            detached = restore_carrier(strict_loads(carrier_raw))
            native = adapt_judge(detached, stop_reason=summary["stop_reason"], draft_version=summary["draft_version"])
            for k in ("request_id", "as_of_date", "draft_version"):
                if summary[k] != native[k]:
                    raise VerifyError("VERIFY_NATIVE_CONTEXT_MISMATCH")
            for item in detached.adapted.evidence_map.values():
                e = item["native"]
                if sha256(e["content"].encode("utf-8")).hexdigest() != e["content_sha256"]:
                    raise VerifyError("VERIFY_CONTENT_HASH_MISMATCH")
            if status != "ERROR":
                citations = {c["citation_id"]: c for c in summary["citations"]}
                if len(citations) != len(summary["citations"]):
                    raise VerifyError("VERIFY_DUPLICATE_CITATION_ID")
                units = [
                    {
                        "text": c["text"],
                        "issue_ids": c["issue_ids"],
                        "evidence_ids": [citations[r]["evidence_id"] for r in c["citation_ids"]],
                        **({"statement_type": c["statement_type"]} if "statement_type" in c else {}),
                    }
                    for c in summary["claims"]
                ]
                model_output = {"units": units, "limitations": deepcopy(summary["limitations"]), "abstain": not units}
                validate_llm_output(model_output, native, native["judge_result"]["usable_evidence_ids"])
                expected = render_draft(native, model_output, [])
                if expected != summary:
                    raise VerifyError("VERIFY_RENDERER_OR_CITATION_MISMATCH")
        elif status != "ERROR":
            # Abstention is a legitimate terminal state, but its display remains code-owned.
            from src.applications.tillegal.agents.response.renderer import render_display_response

            if summary["display_response"] != render_display_response(summary):
                raise VerifyError("VERIFY_RENDERER_MISMATCH")
        raw = snapshot_bytes(summary)
        # The carrier embeds the accumulated archive (up to 4MB) plus judge
        # results, so the combined bound must follow SummaryLimits.max_request_bytes.
        if len(raw) + len(carrier_raw or b"") > 8000000:
            raise VerifyError("VERIFY_INPUT_SIZE_LIMIT")
        return BoundInput(
            raw,
            carrier_raw,
            digest(summary, "summary"),
            digest(strict_loads(carrier_raw), "carrier") if carrier_raw else None,
        )
    except VerifyError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise VerifyError("VERIFY_NATIVE_INTEGRITY_ERROR") from None


def canonical_plan(carrier):
    restored = restore_carrier(carrier)
    native = restored.adapted.native_context
    if native.get("schema_version") in {
        "multi-round-v1",
        "multi-round-packed-v1",
        "multi-round-batched-v1",
        "multi-round-batched-v2",
        "multi-round-batched-v3",
        "multi-round-batched-v4",
    }:
        return deepcopy(native["aggregate"]["canonical_plan"])
    return deepcopy(native["plan"])

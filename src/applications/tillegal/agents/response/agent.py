"""Standalone Summary. One provider call maximum; telemetry is request-local."""

import json
import re
from copy import deepcopy
from time import perf_counter

from src.applications.tillegal.agents.judge.support import GenerationError, GenerationText, canonical_json, strict_json
from src.applications.tillegal.agents.response.adapter import collect_limitations, select_context
from src.applications.tillegal.agents.response.prompts import PROMPT_VERSION, summary_messages
from src.applications.tillegal.agents.response.renderer import render_draft
from src.applications.tillegal.agents.response.schemas import (
    LLM_OUTPUT_SCHEMA,
    SummaryError,
    SummaryLimits,
    empty_result,
    validate_input,
    validate_llm_output,
)


class FixtureSummaryProvider:
    """Explicit response replay only. Does not assess semantics or synthesize law."""

    mode = "mock"
    model = "summary-fixture-no-semantic-evaluation"

    def __init__(self, response):
        self.response = deepcopy(response)

    def generate(self, messages):
        return self.response if isinstance(self.response, str) else json.dumps(self.response, ensure_ascii=False)


def check_provider_schema(provider):
    if getattr(provider, "structured_output", False):
        if getattr(provider, "output_schema", None) != LLM_OUTPUT_SCHEMA:
            raise SummaryError("SUMMARY_PROVIDER_SCHEMA_MISMATCH")


class SummaryAgent:
    def __init__(self, provider, limits=None):
        self.provider = provider
        self.limits = limits or SummaryLimits()

    def summarize(self, value, *, telemetry=None, correction_feedback=None):
        started, stage, limitations = perf_counter(), "input", ["DRAFT_NOT_VERIFIED"]
        info = {
            "prompt_version": PROMPT_VERSION,
            "model": getattr(self.provider, "model", None),
            "provider_mode": getattr(self.provider, "mode", None),
            "provider_calls": 0,
            "error_code": None,
        }
        try:
            value, projected = validate_input(value, self.limits)
            if value["draft_version"] != 1:
                raise SummaryError("SUMMARY_REVISION_ENTRYPOINT_REQUIRED")
            selected, context, context_gaps = select_context(value, projected)
            limitations = collect_limitations(value, selected)
            if value["judge_result"]["status"] == "ERROR":
                raise SummaryError("SUMMARY_JUDGE_ERROR")
            if not selected:
                return render_draft(
                    value,
                    {"units": [], "limitations": ["NO_USABLE_EVIDENCE"], "abstain": True},
                    limitations,
                    context_gaps,
                )
            stage = "prompt"
            messages = summary_messages(value, selected, context, self.limits, correction_feedback=correction_feedback)
            info["input_bytes"] = len(canonical_json(messages))
            stage = "provider"
            check_provider_schema(self.provider)
            info["provider_calls"] = 1
            raw = self.provider.generate(deepcopy(messages))
            if isinstance(raw, GenerationText):
                info["provider"] = self._metadata(raw.metadata)
            stage = "output"
            if not isinstance(raw, str):
                raise SummaryError("SUMMARY_INVALID_OUTPUT_SCHEMA")
            if len(raw) > self.limits.max_output_chars:
                raise SummaryError("SUMMARY_OUTPUT_LIMIT")
            try:
                parsed = strict_json(raw)
            except (ValueError, RecursionError):
                raise SummaryError("SUMMARY_INVALID_OUTPUT_JSON") from None
            try:
                model_output = validate_llm_output(parsed, value, [e["evidence_id"] for e in selected], context_gaps)
            except SummaryError as exc:
                salvaged = None
                salvage_codes = {
                    "SUMMARY_CONTEXT_SCOPE_REQUIRED",
                    "SUMMARY_ISSUE_EVIDENCE_MAPPING_MISMATCH",
                    "SUMMARY_INVALID_OUTPUT_REFERENCE",
                }
                if exc.code in salvage_codes and exc.diagnostic:
                    from .schemas import salvage_scope_violations

                    candidate = salvage_scope_violations(
                        deepcopy(parsed), value, exc.diagnostic.get("violations", [])
                    )
                    if candidate is not None:
                        repaired, salvage_stats = candidate
                        try:
                            model_output = validate_llm_output(
                                repaired, value, [e["evidence_id"] for e in selected], context_gaps
                            )
                        except SummaryError:
                            salvaged = None
                        else:
                            salvaged = salvage_stats
                if salvaged is not None:
                    # Deterministic repair beat the retry loop: record and proceed.
                    info["scope_salvage"] = salvaged
                    from src.framework.observability.events import log_event

                    log_event(
                        "summary_scope_salvaged",
                        component="agents.response",
                        request_id=value.get("request_id"),
                        **salvaged,
                    )
                else:
                    if exc.diagnostic:
                        info["scope_diagnostic"] = deepcopy(exc.diagnostic)
                    if exc.code == "SUMMARY_INVALID_OUTPUT_REFERENCE":
                        allowed_issues = {i["issue_id"] for i in value["query_plan"]["issues"]}
                        allowed_evidence = {e["evidence_id"] for e in selected}
                        # Only counts/indexes: never record arbitrary model strings or raw responses.
                        info["reference_diagnostics"] = [
                            {
                                "unit_index": index,
                                "invalid_issue_count": len(set(unit["issue_ids"]) - allowed_issues),
                                "invalid_evidence_count": len(set(unit["evidence_ids"]) - allowed_evidence),
                            }
                            for index, unit in enumerate(parsed["units"])
                            if not set(unit["issue_ids"]) <= allowed_issues
                            or not set(unit["evidence_ids"]) <= allowed_evidence
                        ]
                    raise

            if any(e["native"].get("document_binding") for e in value["carrier"]["adapted"]["evidence_map"].values()):
                info["model_limitations_not_published"] = len(model_output["limitations"])

            # Deterministic removal guard only; paraphrase faithfulness needs future Verify.
            if value["verification_report"] is not None:
                old = {c["claim_id"]: c["text"] for c in value["previous_draft"]["claims"]}
                removed = {
                    old[r["claim_id"]] for r in value["verification_report"]["claim_reports"] if r["action"] == "remove"
                }
                if any(u["text"] in removed for u in model_output["units"]):
                    raise SummaryError("SUMMARY_REMOVED_CLAIM_REPEATED")
            stage = "render"
            return render_draft(value, model_output, limitations, context_gaps)
        except (SummaryError, GenerationError) as exc:
            code = (
                exc.code
                if isinstance(exc.code, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", exc.code)
                else "SUMMARY_PROVIDER_ERROR"
            )
            info["error_code"] = code
            if isinstance(getattr(exc, "metadata", None), dict):
                info["provider"] = self._metadata(exc.metadata)
            return empty_result(value, code=code, stage=stage, limitations=limitations)
        except TimeoutError:
            code = "SUMMARY_PROVIDER_TIMEOUT" if stage == "provider" else "SUMMARY_INTERNAL_ERROR"
            info["error_code"] = code
            return empty_result(value, code=code, stage=stage, limitations=limitations)
        except Exception:
            code = "SUMMARY_PROVIDER_ERROR" if stage == "provider" else "SUMMARY_INTERNAL_ERROR"
            info["error_code"] = code
            return empty_result(value, code=code, stage=stage, limitations=limitations)
        finally:
            info.update(stage=stage, latency_ms=round((perf_counter() - started) * 1000, 3))
            if telemetry is not None:
                telemetry.update(deepcopy(info))

    @staticmethod
    def _metadata(metadata):
        return {
            k: deepcopy(v)
            for k, v in metadata.items()
            if k
            in (
                "requested_model",
                "returned_model",
                "usage",
                "stop_reason",
                "http_status",
                "latency_ms",
                "api_status",
                "error_reason",
                "timeout_kind",
            )
        }

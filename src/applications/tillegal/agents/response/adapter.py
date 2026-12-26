"""Pure native Judge carrier projection; no retrieval/model/database access."""

from copy import deepcopy
from dataclasses import asdict

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.support import canonical_json

from .schemas import SummaryError


def validate_native(value):
    try:
        if set(value) != {
            "schema_version",
            "carrier",
            "request_id",
            "question",
            "query_plan",
            "as_of_date",
            "draft_version",
            "stop_reason",
            "previous_draft",
            "verification_report",
            "judge_result",
        }:
            raise ValueError("fields")
        version = value["draft_version"]
        if type(version) is not int or not 1 <= version <= 32:
            raise ValueError("version")
        if value["schema_version"] != ("2" if version == 1 else "3"):
            raise ValueError("version/schema")
        if (value["previous_draft"] is None) != (value["verification_report"] is None):
            raise ValueError("revision binding pair")
        if value["previous_draft"] is not None:
            from src.applications.tillegal.agents.verify.integration import check_report

            previous = value["previous_draft"]
            if version != previous["draft_version"] + 1:
                raise ValueError("revision version")
            check_report(previous, value["carrier"], value["verification_report"])
        carrier = value["carrier"]
        if set(carrier) != {"adapted", "judge_result", "telemetry"}:
            raise ValueError("carrier fields")
        restored = restore_judge_carrier(carrier)
        ji = restored.adapted.judge_input
        if value["judge_result"] != carrier["judge_result"]:
            raise ValueError("judge result mismatch")
        for key in ("request_id", "question", "query_plan", "as_of_date"):
            if value[key] != ji[key]:
                raise ValueError("context mismatch")
        if not isinstance(value["stop_reason"], str) or not 1 <= len(value["stop_reason"]) <= 256:
            raise ValueError("stop reason")
        projected = deepcopy(ji)
        return deepcopy(value), projected
    except SummaryError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError):
        raise SummaryError("SUMMARY_INVALID_NATIVE_CARRIER") from None


def adapt_judge(result: NativeJudgeResult, *, stop_reason="single_pass_completed", draft_version=1):
    ji = result.adapted.judge_input
    value = {
        "schema_version": "2" if draft_version == 1 else "3",
        "carrier": asdict(result),
        **{k: deepcopy(ji[k]) for k in ("request_id", "question", "query_plan", "as_of_date")},
        "draft_version": draft_version,
        "stop_reason": stop_reason,
        "previous_draft": None,
        "verification_report": None,
        "judge_result": deepcopy(result.judge_result),
    }
    from .schemas import SummaryLimits

    request_bytes = len(canonical_json(value))
    if request_bytes > SummaryLimits().max_request_bytes:
        error = SummaryError("SUMMARY_REQUEST_LIMIT")
        error.diagnostic = {"request_bytes": request_bytes, "max_request_bytes": SummaryLimits().max_request_bytes}
        raise error
    return validate_native(value)[0]


def select_context(value, projected):
    allowed = set(value["carrier"]["judge_result"]["usable_evidence_ids"])
    selected = [deepcopy(e) for e in projected["evidence"] if e["evidence_id"] in allowed]
    gaps = []
    for e in selected:
        if "DOCUMENT_DESCRIPTION_ONLY" in e.get("warnings", []):
            eid = e["evidence_id"]
            issue_ids = list(
                dict.fromkeys(
                    i
                    for link in projected["context"]["native_search"]["links"]
                    if link["evidence_id"] == eid
                    for i in link["issue_ids"]
                )
            )
            gaps.append(
                {
                    "gap_id": "gap:" + eid,
                    "group_id": "group:" + eid,
                    "kind": "OMITTED_CHUNKS",
                    "issue_ids": issue_ids,
                    "evidence_ids": [eid],
                    "related_evidence_ids": [],
                    "omitted_chunk_ids": [],
                    "non_usable_evidence_ids": [],
                    "seed_chunk_id": e["chunk_id"],
                    "scope_status": "MAPPED" if issue_ids else "GROUP_ONLY_UNKNOWN_ISSUES",
                    "statement_policy": "SOURCE_STATEMENTS_ONLY_SEMANTIC_EFFECT_UNKNOWN",
                }
            )
    # Query associations are intent only; claim validation uses Judge issue_checks.
    context = {
        "representation": "retrieval_chunk_content",
        "context_gaps": gaps,
        "limitations": deepcopy(projected["context"]["limitations"]),
        "warnings": deepcopy(projected["context"]["native_search"]["warnings"]),
    }
    if projected["context"].get("packing_scope"):
        context["judge_packing_scope"] = deepcopy(projected["context"]["packing_scope"])
    return selected, context, gaps


def collect_limitations(value, selected):
    judge = value["carrier"]["judge_result"]
    limits = [
        "DRAFT_NOT_VERIFIED",
        "CITATION_MAPPING_IS_STRUCTURAL_NOT_SEMANTIC",
        "NATIVE_CHUNK_NOT_VERIFIED_QUOTE",
        "LEGAL_VERSION_AND_CONTEXT_NOT_VERIFIED",
    ]
    if judge["status"] == "INSUFFICIENT":
        limits.append("JUDGE_INSUFFICIENT")
    description_scope = any(
        e["native"].get("document_binding") for e in value["carrier"]["adapted"]["evidence_map"].values()
    )
    if description_scope and judge["missing_items"]:
        limits.append("Còn khoảng trống chứng cứ; chưa đủ căn cứ trả lời đầy đủ các mục tiêu.")
    elif not description_scope:
        limits += judge["missing_items"]
    native_context = value["carrier"]["adapted"]["native_context"]
    if native_context.get("schema_version") in {
        "multi-round-batched-v1",
        "multi-round-batched-v2",
        "multi-round-batched-v3",
        "multi-round-batched-v4",
    }:
        manifest = native_context["manifest"]
        if native_context["schema_version"] in {
            "multi-round-batched-v2",
            "multi-round-batched-v3",
            "multi-round-batched-v4",
        }:
            from ..judge.related_batches import pending_checks

            for check in pending_checks(manifest["cross_checks"], manifest["cross_records"]):
                limits.append(
                    check["issue_id"] + ": Chưa giải quyết đối chiếu điều kiện/ngoại lệ hoặc dẫn chiếu nguồn."
                )
        count = len({eid for b in manifest["batches"] for eid in b["evidence_ids"]})
        limits.append(
            f"Judge đã xử lý {count}/{count} đoạn nguồn qua {len(manifest['batches'])} batch "
            "và tổng hợp kết quả; việc bao phủ nguồn không chứng minh kết luận đã được xác minh pháp lý."
        )
    projected_context = value["carrier"]["adapted"]["judge_input"]["context"]
    scope = projected_context.get("packing_scope")
    if scope:
        if scope["omitted"]:
            limits.append(
                f"Judge chỉ đánh giá {scope['archive_evidence_count'] - len(scope['omitted'])}/"
                f"{scope['archive_evidence_count']} đoạn nguồn trong ngân sách context; "
                "phần bị lược chưa được đánh giá, không chứng minh đã đủ điều kiện hoặc ngoại lệ."
            )
        for iid in scope["blocked_full_issue_ids"]:
            limits.append(iid + ": Chưa đánh giá đủ phạm vi do thiếu nguồn được chọn hoặc conflict bị lược.")
    limits += projected_context["native_search"]["warnings"]
    for check in judge["issue_checks"]:
        if check["coverage"] != "full":
            limits.append(check["issue_id"] + ": Chưa đủ căn cứ để trả lời toàn bộ vấn đề.")
    for item in selected:
        scope = item.get("document_scope")
        if scope:
            limits.append(
                f"Chỉ đọc {scope['included_chunks']}/{scope['total_chunks']} đoạn theo độ liên quan; "
                "các đoạn khác và lịch sử hiệu lực chưa được kiểm chứng. "
                "Chỉ mô tả nguồn, không kết luận nghĩa vụ hiện hành."
            )
        limits.extend(item.get("warnings", []))
        limits.append("USAGE_POLICY:" + item.get("usage_policy", "UNKNOWN"))
        if item.get("temporal_status") == "UNKNOWN":
            limits.append(item["evidence_id"] + ":APPLICABILITY_AT_AS_OF_DATE_NOT_VERIFIED")
    return list(dict.fromkeys(limits))

"""Wire-only incremental projection; original evidence remains in the carrier."""

from copy import deepcopy

from .adapter import restore_judge_carrier
from .schemas import validate_output
from .support import canonical_json

PROMPT = """
Đánh giá nối tiếp: previous_assessment là báo cáo của vòng trước, không phải văn bản pháp luật.
Nguồn có content_representation=previous_assessment_reference chỉ có ID và metadata; nội dung gốc
không được gửi lại. Không tuyên bố đã đọc lại nguồn đó hoặc tự tạo quote từ báo cáo.
QUAN TRỌNG về evidence_ids: mỗi issue_checks[].evidence_ids chỉ được chứa (a) nguồn có nội dung
được gửi lại đầy đủ trong request này, hoặc (b) nguồn đã nằm trong issue_checks của
previous_assessment cho CÙNG issue_id đó. Tuyệt đối không đưa ID từ missing_items, next_queries
hay danh mục nguồn vào evidence_ids khi nó không thỏa (a) hoặc (b) — những nguồn đó chỉ được
nêu trong missing_items/next_queries.
Đọc nguồn mới và các đoạn cũ được gửi lại để đối chiếu, cập nhật từng issue và danh sách nguồn dùng được.
Giữ các điều kiện, ngoại lệ, phủ định và gaps từ báo cáo trước trừ khi có căn cứ mới giải quyết rõ.
Nguồn cũ đã được chấp nhận nhưng không gửi lại nội dung vẫn giữ quyết định dùng được cho đúng issue;
không bỏ nguồn đó chỉ vì vòng này chỉ có ID/metadata. Chỉ đánh giá lại việc loại nguồn khi đã đọc lại
nội dung để đối chiếu. Giữ nguồn không có nghĩa issue đã full hay gaps đã được giải quyết.
Nguồn trước đã bị đánh giá không liên quan không tự trở thành usable chỉ vì có ID trong danh mục.
Nếu cần đọc lại nguồn cũ ngoài request để giải quyết mâu thuẫn/điều kiện, giữ INSUFFICIENT và nêu
chính xác nguồn/vị trí cần tìm trong missing_items và next_queries. Không suy đủ từ các nhãn cũ.
"""


def project(current, previous):
    """Return None on incompatible scope; never reuse an unrelated/changed archive."""
    if previous is None:
        return None
    from dataclasses import asdict

    from .evidence_relations import relations

    old = restore_judge_carrier(asdict(previous))
    before, after = old.adapted, current
    a, b = before.judge_input, after.judge_input
    if old.judge_result["status"] != "INSUFFICIENT":
        return None
    if any(a[k] != b[k] for k in ("request_id", "question", "query_plan", "as_of_date")):
        return None
    old_rounds = before.native_context.get("aggregate", {}).get("search_rounds", [])
    new_rounds = after.native_context.get("aggregate", {}).get("search_rounds", [])
    if not old_rounds or len(new_rounds) <= len(old_rounds) or new_rounds[: len(old_rounds)] != old_rounds:
        return None
    old_ids = set(before.evidence_map)
    if not old_ids <= set(after.evidence_map):
        return None
    if any(
        canonical_json(before.evidence_map[e]["native"]) != canonical_json(after.evidence_map[e]["native"])
        for e in old_ids
    ):
        return None
    fresh = set(after.evidence_map) - old_ids
    # New issue associations require reassessing the old source itself.
    for eid in old_ids:

        def issues(entry):
            return {i for o in entry["occurrences"] for i in o["issue_ids"]}

        if issues(after.evidence_map[eid]) - issues(before.evidence_map[eid]):
            fresh.add(eid)
    if not fresh:
        return None
    reread = set()
    for edge in relations(after):
        if fresh.intersection(edge["evidence_ids"]):
            reread.update(old_ids.intersection(edge["evidence_ids"]))
    for group in after.native_context["aggregate"]["diagnostics"]:
        if fresh.intersection(group["evidence_ids"]):
            reread.update(old_ids.intersection(group["evidence_ids"]))
    included = fresh | reread
    payload = deepcopy(b)
    for evidence in payload["evidence"]:
        if evidence["evidence_id"] not in included:
            evidence.pop("content", None)
            evidence["content_representation"] = "previous_assessment_reference"
    payload["previous_assessment"] = deepcopy(old.judge_result)
    return payload, {
        "policy": "previous-report-new-sources-v1",
        "previous_round": a["search_rounds_completed"],
        "new_evidence_ids": sorted(fresh),
        "reread_evidence_ids": sorted(reread),
        "report_only_evidence_ids": sorted(old_ids - included),
    }


def retain_unread_accepted(result, previous_result, manifest, judge_input):
    """Carry forward unchanged accepted issue/source links not reassessed this round.

    No coverage upgrade or gap removal. Reread sources follow the new assessment;
    new sources never inherit approval merely by existing in the archive.
    """
    if result["status"] == "ERROR":
        return result, []
    unread = set(manifest["report_only_evidence_ids"])
    approved = set(previous_result["usable_evidence_ids"]) & unread
    prior = {
        check["issue_id"]: set(check["evidence_ids"]) & approved
        for check in previous_result["issue_checks"]
    }
    merged = deepcopy(result)
    retained = []
    usable = set(merged["usable_evidence_ids"])
    for check in merged["issue_checks"]:
        accepted = prior.get(check["issue_id"], set())
        if not accepted:
            continue
        current = set(check["evidence_ids"])
        for eid in sorted(accepted):
            if eid not in current or eid not in usable:
                retained.append({"issue_id": check["issue_id"], "evidence_id": eid})
        check["evidence_ids"] = sorted(current | accepted)
        # An old source can support a partial answer; it cannot close new gaps.
        if check["coverage"] == "none":
            check["coverage"] = "partial"
        usable.update(accepted)
    merged["usable_evidence_ids"] = sorted(usable)
    return validate_output(merged, judge_input), retained

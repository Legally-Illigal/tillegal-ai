"""Freeze ViLegalVerify-50 v1.1 by removing absolutizing words from P1_omitted_exception.

Reads `vi_legal_verify_50.json`, writes `vi_legal_verify_50_v1_1.json` and
`dataset_audit_v1_1.md` with full changelog. Never modifies v1.0.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

DIR = Path(__file__).resolve().parent
V1_0_PATH = DIR / "vi_legal_verify_50.json"
V1_1_PATH = DIR / "vi_legal_verify_50_v1_1.json"
AUDIT_V1_1_PATH = DIR / "dataset_audit_v1_1.md"

EDITS: dict[str, tuple[str, str]] = {
    "VLV-25": (
        "Việc thực hiện quyền nhân thân và quyền tài sản đối với tác phẩm có đồng tác giả phải có sự thỏa thuận của các đồng tác giả.",
        "Bỏ cụm từ tuyệt đối hóa 'luôn bắt buộc' -> 'phải', giữ đúng bản chất lược bỏ ngoại lệ tại khoản 3 Điều 12a.",
    ),
    "VLV-26": (
        "Tổ chức, cá nhân đầu tư tài chính và cơ sở vật chất - kỹ thuật để sản xuất tác phẩm điện ảnh là chủ sở hữu các quyền quy định tại khoản 3 Điều 19 và khoản 1 Điều 20 Luật Sở hữu trí tuệ.",
        "Bỏ từ tuyệt đối hóa 'luôn' để tránh biến ca lược bỏ ngoại lệ thành mâu thuẫn trực tiếp (CONTRADICTED).",
    ),
    "VLV-28": (
        "Tổ chức giao nhiệm vụ sáng tạo tác phẩm cho tác giả thuộc tổ chức mình là chủ sở hữu các quyền quy định tại Điều 20 và khoản 3 Điều 19 của Luật Sở hữu trí tuệ.",
        "Bỏ 'mặc nhiên' và 'trong mọi trường hợp', giữ đúng bản chất lược bỏ ngoại lệ 'trừ trường hợp có thoả thuận khác' tại khoản 1 Điều 39.",
    ),
    "VLV-29": (
        "Sau khi nhận được thông báo của Văn phòng quốc tế về Đơn Madrid có chỉ định Việt Nam, cơ quan quản lý nhà nước về quyền sở hữu công nghiệp tiến hành thẩm định nội dung đơn như đối với đơn đăng ký nhãn hiệu nộp theo thể thức quốc gia và kết luận trong thời hạn 12 tháng.",
        "Bỏ từ tuyệt đối hóa 'luôn', giữ đúng bản chất lược bỏ ngoại lệ 'trừ trường hợp quy định tại các khoản 3 và 10 Điều này'.",
    ),
}


def main() -> None:
    raw = json.loads(V1_0_PATH.read_text(encoding="utf-8"))
    v1_1 = deepcopy(raw)
    v1_1["dataset_id"] = "ViLegalVerify-50-v1.1"
    v1_1["version"] = "1.1.0"

    changelog_rows: list[tuple[str, str, str, str]] = []
    for case in v1_1["cases"]:
        cid = case["case_id"]
        if cid in EDITS:
            old_claim = case["claim_text"]
            new_claim, reason = EDITS[cid]
            case["claim_text"] = new_claim
            changelog_rows.append((cid, old_claim, new_claim, reason))

    V1_1_PATH.write_text(json.dumps(v1_1, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# ViLegalVerify-50 v1.1 Dataset Audit & Changelog",
        "",
        f"- **Dataset ID:** `{v1_1['dataset_id']}` (frozen `v1.1.0`, {len(v1_1['cases'])} ca)",
        "- **Mục đích nâng cấp v1.0 -> v1.1:** Loại bỏ các từ tuyệt đối hóa (`luôn`, `mặc nhiên`, `trong mọi trường hợp`) trong nhóm `P1_omitted_exception` để phân tách rành mạch ranh giới giữa `PARTIALLY_SUPPORTED` (bỏ sót ngoại lệ) và `CONTRADICTED` (phủ định trực tiếp ngoại lệ). `VLV-27` không chứa từ tuyệt đối hóa nên giữ nguyên.",
        "",
        "## Changelog (v1.0 -> v1.1)",
        "",
        "| Case ID | Claim v1.0 | Claim v1.1 | Lý do chỉnh sửa |",
        "| :---: | :--- | :--- | :--- |",
    ]
    for cid, old_c, new_c, reason in changelog_rows:
        lines.append(
            f"| `{cid}` | {old_c.replace('|', '\\|')} | {new_c.replace('|', '\\|')} | {reason} |"
        )

    lines.extend(
        [
            "",
            "## Toàn bộ 50 ca (v1.1)",
            "",
            "| ID | Gold Label | Subtype | Type | Claim | Citations | Gold Rationale |",
            "| :---: | :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for c in v1_1["cases"]:
        cits = ", ".join(
            f"{x['citation_id']}:{x['passage_id']}" + (" (trunc)" if x["is_truncated"] else "")
            for x in c["citations"]
        )
        claim = c["claim_text"].replace("|", "\\|").replace("\n", " ")
        rat = c["gold_rationale"].replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| `{c['case_id']}` | `{c['gold_label']}` | `{c['error_subtype']}` | `{c['statement_type']}` | {claim} | {cits} | {rat} |"
        )

    AUDIT_V1_1_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Froze {len(v1_1['cases'])} cases to {V1_1_PATH} ({len(changelog_rows)} P1 edits recorded in {AUDIT_V1_1_PATH})")


if __name__ == "__main__":
    main()

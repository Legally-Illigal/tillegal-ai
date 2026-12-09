"""Build ViLegalVerify-50 dataset and dataset_audit.md from real Supabase passages.

Reads `experiments/verify_eval/source_passages.json` (never fabricates legal text),
writes `experiments/verify_eval/vi_legal_verify_50.json` and `dataset_audit.md`.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

DIR = Path(__file__).resolve().parent
PASSAGES_PATH = DIR / "source_passages.json"
DATASET_PATH = DIR / "vi_legal_verify_50.json"
AUDIT_PATH = DIR / "dataset_audit.md"


def load_passages() -> dict[str, dict]:
    items = json.loads(PASSAGES_PATH.read_text(encoding="utf-8"))
    return {item["passage_id"]: item for item in items}


def make_citation(
    passages: dict[str, dict],
    passage_id: str,
    citation_id: str = "R1",
    *,
    truncate_before: str | None = None,
    truncate_after: str | None = None,
) -> dict:
    p = passages[passage_id]
    content = p["content"]
    is_truncated = False
    if truncate_before is not None:
        idx = content.index(truncate_before)
        content = content[:idx].rstrip()
        is_truncated = True
    elif truncate_after is not None:
        idx = content.index(truncate_after)
        content = content[: idx + len(truncate_after)].rstrip()
        is_truncated = True
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return {
        "passage_id": passage_id,
        "citation_id": citation_id,
        "document_id": p["document_id"],
        "chunk_id": p["chunk_id"],
        "node_id": p["node_id"],
        "document_structure_id": p["document_structure_id"],
        "title": p["title"],
        "source_url": p["source_url"],
        "issued_on": p["issued_on"],
        "effective_from": p["effective_from"],
        "effective_to": p["effective_to"],
        "effect_status_reported": p["effect_status_reported"],
        "source_snapshot_id": p["source_snapshot_id"],
        "content": content,
        "content_sha256": sha,
        "is_truncated": is_truncated,
    }


def build_cases(p: dict[str, dict]) -> list[dict]:
    cases: list[dict] = [
        # =====================================================================
        # 1. SUPPORTED (12 cases: 7 S1 + 3 S2 + 2 S3)
        # =====================================================================
        {
            "case_id": "VLV-01",
            "gold_label": "SUPPORTED",
            "error_subtype": "S1_faithful_paraphrase",
            "statement_type": "source_statement",
            "question": "Thời hạn nộp đơn để hưởng quyền ưu tiên theo Công ước Paris đối với sáng chế, kiểu dáng công nghiệp và nhãn hiệu là bao lâu?",
            "supplied_facts": [],
            "claim_text": "Để hưởng quyền ưu tiên theo Công ước Paris, đơn đăng ký phải được nộp trong thời hạn 06 tháng đối với kiểu dáng công nghiệp hoặc nhãn hiệu và 12 tháng đối với sáng chế kể từ ngày nộp đơn đầu tiên, cùng các điều kiện khác theo quy định.",
            "citations": [make_citation(p, "P01", "R1")],
            "gold_rationale": "Diễn đạt lại chính xác điểm c khoản 1 Điều 12 NĐ 65/2023/NĐ-CP: giữ đúng đối tượng, thời hạn 06 tháng (KDCN/nhãn hiệu), 12 tháng (sáng chế), mốc tính từ ngày nộp đơn đầu tiên và lưu ý về các điều kiện kèm theo.",
        },
        {
            "case_id": "VLV-02",
            "gold_label": "SUPPORTED",
            "error_subtype": "S1_faithful_paraphrase",
            "statement_type": "source_statement",
            "question": "Thời hạn để Đơn PCT có chỉ định hoặc chọn Việt Nam vào giai đoạn quốc gia là bao lâu?",
            "supplied_facts": [],
            "claim_text": "Đối với Đơn PCT có chỉ định hoặc chọn Việt Nam, để vào giai đoạn quốc gia thì người nộp đơn phải nộp các tài liệu theo quy định cho cơ quan quản lý nhà nước về quyền sở hữu công nghiệp trong thời hạn 31 tháng tính từ ngày ưu tiên (nếu có yêu cầu hưởng quyền ưu tiên) hoặc từ ngày nộp đơn quốc tế.",
            "citations": [make_citation(p, "P03", "R1")],
            "gold_rationale": "Khớp đầy đủ với khoản 3 Điều 19 NĐ 65/2023/NĐ-CP về chủ thể nộp đơn, cơ quan tiếp nhận, thời hạn 31 tháng và hai mốc tính (ngày ưu tiên hoặc ngày nộp đơn quốc tế).",
        },
        {
            "case_id": "VLV-03",
            "gold_label": "SUPPORTED",
            "error_subtype": "S1_faithful_paraphrase",
            "statement_type": "source_statement",
            "question": "Số lần và thời hạn gia hạn hiệu lực Bằng độc quyền kiểu dáng công nghiệp và Giấy chứng nhận đăng ký nhãn hiệu được quy định như thế nào?",
            "supplied_facts": [],
            "claim_text": "Bằng độc quyền kiểu dáng công nghiệp được gia hạn tối đa 02 lần liên tiếp, mỗi lần 05 năm (nếu có nhiều phương án thì có thể gia hạn toàn bộ hoặc một số phương án nhưng phải gồm phương án cơ bản); còn Giấy chứng nhận đăng ký nhãn hiệu được gia hạn nhiều lần liên tiếp, mỗi lần 10 năm cho toàn bộ hoặc một phần danh mục hàng hóa, dịch vụ.",
            "citations": [make_citation(p, "P09", "R1")],
            "gold_rationale": "Diễn đạt đầy đủ và trung thành toàn bộ khoản 1 Điều 31 NĐ 65/2023/NĐ-CP, giữ nguyên mọi số liệu (02 lần, 05 năm, nhiều lần, 10 năm) và điều kiện về phương án cơ bản.",
        },
        {
            "case_id": "VLV-04",
            "gold_label": "SUPPORTED",
            "error_subtype": "S1_faithful_paraphrase",
            "statement_type": "source_statement",
            "question": "Việc thực hiện quyền đối với tác phẩm có đồng tác giả được quy định ra sao?",
            "supplied_facts": [],
            "claim_text": "Việc thực hiện quyền nhân thân và quyền tài sản đối với tác phẩm có đồng tác giả phải có sự thỏa thuận của các đồng tác giả, trừ trường hợp tác phẩm có phần riêng biệt tách ra sử dụng độc lập mà không làm phương hại đến phần của đồng tác giả khác hoặc luật khác có quy định khác.",
            "citations": [make_citation(p, "P11", "R1")],
            "gold_rationale": "Giữ nguyên cả quy tắc chung (phải có sự thỏa thuận) lẫn đầy đủ hai ngoại lệ trong khoản 3 Điều 12a Luật SHTT hợp nhất (67/VBHN-VPQH).",
        },
        {
            "case_id": "VLV-05",
            "gold_label": "SUPPORTED",
            "error_subtype": "S1_faithful_paraphrase",
            "statement_type": "source_statement",
            "question": "Sử dụng tác phẩm đã công bố để minh họa trong giảng dạy có được miễn xin phép và trả tiền bản quyền không?",
            "supplied_facts": [],
            "claim_text": "Việc sử dụng hợp lý tác phẩm đã công bố để minh họa trong bài giảng, ấn phẩm, cuộc biểu diễn, bản ghi âm, ghi hình hoặc chương trình phát sóng nhằm giảng dạy không phải xin phép và không phải trả tiền bản quyền nhưng phải thông tin về tên tác giả và nguồn gốc, xuất xứ; nếu cung cấp trong mạng máy tính nội bộ thì phải có biện pháp kỹ thuật bảo đảm chỉ người học và người dạy trong buổi học đó tiếp cận được.",
            "citations": [make_citation(p, "P14", "R1")],
            "gold_rationale": "Khớp trọn vẹn mọi yếu tố của điểm c khoản 1 Điều 25 Luật SHTT hợp nhất: miễn xin phép/tiền bản quyền, điều kiện ghi tên tác giả/nguồn gốc và điều kiện kỹ thuật cho mạng nội bộ.",
        },
        {
            "case_id": "VLV-06",
            "gold_label": "SUPPORTED",
            "error_subtype": "S1_faithful_paraphrase",
            "statement_type": "source_statement",
            "question": "Tổ chức, cá nhân có quyền và trách nhiệm gì trong việc bảo vệ quyền sở hữu trí tuệ?",
            "supplied_facts": [],
            "claim_text": "Tổ chức, cá nhân có quyền áp dụng các biện pháp được pháp luật cho phép để tự bảo vệ quyền sở hữu trí tuệ của mình, đồng thời có trách nhiệm tôn trọng quyền sở hữu trí tuệ của tổ chức, cá nhân khác theo Luật Sở hữu trí tuệ và các quy định pháp luật có liên quan.",
            "citations": [make_citation(p, "P22", "R1")],
            "gold_rationale": "Diễn đạt sát nghĩa hoàn toàn Điều 9 Luật SHTT hợp nhất về cả quyền tự bảo vệ lẫn trách nhiệm tôn trọng quyền SHTT của người khác.",
        },
        {
            "case_id": "VLV-07",
            "gold_label": "SUPPORTED",
            "error_subtype": "S1_faithful_paraphrase",
            "statement_type": "source_statement",
            "question": "Tổ chức, cá nhân đã được cấp Giấy chứng nhận đăng ký quyền tác giả có phải chứng minh quyền của mình khi xảy ra tranh chấp không?",
            "supplied_facts": [],
            "claim_text": "Tổ chức, cá nhân đã được cấp Giấy chứng nhận đăng ký quyền tác giả hoặc Giấy chứng nhận đăng ký quyền liên quan không có nghĩa vụ chứng minh quyền đó thuộc về mình khi xảy ra tranh chấp, trừ trường hợp có chứng cứ ngược lại.",
            "citations": [make_citation(p, "P26", "R1")],
            "gold_rationale": "Trung thành tuyệt đối với khoản 3 Điều 49 Luật SHTT hợp nhất, giữ nguyên cả miễn nghĩa vụ chứng minh và ngoại lệ có chứng cứ ngược lại.",
        },
        # S2: Multi-citation joint (3 cases)
        {
            "case_id": "VLV-08",
            "gold_label": "SUPPORTED",
            "error_subtype": "S2_multi_citation_joint",
            "statement_type": "source_statement",
            "question": "Những tổ chức, cá nhân nào có tác phẩm được bảo hộ quyền tác giả tại Việt Nam?",
            "supplied_facts": [],
            "claim_text": "Tổ chức, cá nhân có tác phẩm được bảo hộ quyền tác giả bao gồm người trực tiếp sáng tạo ra tác phẩm và chủ sở hữu quyền tác giả theo Điều 37 đến Điều 42, gồm tổ chức, cá nhân Việt Nam; tổ chức, cá nhân nước ngoài có tác phẩm công bố lần đầu tại Việt Nam (chưa công bố ở nước nào khác) hoặc công bố đồng thời tại Việt Nam trong 30 ngày kể từ ngày công bố lần đầu ở nước khác; hoặc được bảo hộ tại Việt Nam theo điều ước quốc tế mà Việt Nam là thành viên.",
            "citations": [make_citation(p, "P30", "R1"), make_citation(p, "P29", "R2")],
            "gold_rationale": "R1 (Điều 13 K1) cung cấp khái niệm người trực tiếp sáng tạo và chủ sở hữu quyền tác giả; R2 (Điều 13 K2) cung cấp phạm vi quốc tịch và điều kiện công bố 30 ngày / điều ước quốc tế. Từng nguồn chỉ hỗ trợ một phần, gộp cả hai nguồn (joint) hỗ trợ đầy đủ toàn bộ claim.",
        },
        {
            "case_id": "VLV-09",
            "gold_label": "SUPPORTED",
            "error_subtype": "S2_multi_citation_joint",
            "statement_type": "source_statement",
            "question": "Tác phẩm viết dưới dạng chữ viết và tác phẩm phái sinh được bảo hộ quyền tác giả như thế nào?",
            "supplied_facts": [],
            "claim_text": "Tác phẩm văn học, khoa học, sách giáo khoa, giáo trình và tác phẩm khác thể hiện dưới dạng chữ viết hoặc ký tự khác thuộc loại hình tác phẩm được bảo hộ quyền tác giả; đối với tác phẩm phái sinh, tác phẩm này chỉ được bảo hộ theo khoản 1 Điều 14 nếu không gây phương hại đến quyền tác giả đối với tác phẩm được dùng để làm tác phẩm phái sinh.",
            "citations": [make_citation(p, "P32", "R1"), make_citation(p, "P31", "R2")],
            "gold_rationale": "R1 (Điều 14 K1a) hỗ trợ vế loại hình tác phẩm chữ viết; R2 (Điều 14 K2) hỗ trợ vế điều kiện bảo hộ tác phẩm phái sinh. Kết hợp R1 + R2 cho kết luận joint SUPPORTED.",
        },
        {
            "case_id": "VLV-10",
            "gold_label": "SUPPORTED",
            "error_subtype": "S2_multi_citation_joint",
            "statement_type": "source_statement",
            "question": "Những trường hợp nào cuộc biểu diễn được bảo hộ quyền liên quan theo Điều 17 Luật SHTT?",
            "supplied_facts": [],
            "claim_text": "Cuộc biểu diễn được bảo hộ quyền liên quan nếu do công dân Việt Nam thực hiện tại Việt Nam hoặc ở nước ngoài, hoặc nếu được định hình trên bản ghi âm, ghi hình được bảo hộ theo Điều 30 của Luật Sở hữu trí tuệ.",
            "citations": [make_citation(p, "P34", "R1"), make_citation(p, "P33", "R2")],
            "gold_rationale": "R1 (Điều 17 K1a) hỗ trợ trường hợp công dân Việt Nam thực hiện; R2 (Điều 17 K1c) hỗ trợ trường hợp định hình trên bản ghi âm, ghi hình theo Điều 30. Kết hợp cả 2 nguồn cho joint SUPPORTED.",
        },
        # S3: Application supported (2 cases)
        {
            "case_id": "VLV-11",
            "gold_label": "SUPPORTED",
            "error_subtype": "S3_application_supported",
            "statement_type": "application",
            "question": "Công ty A đã nộp đơn đầu tiên đăng ký nhãn hiệu tại nước ngoài và nộp đơn đăng ký nhãn hiệu tại Việt Nam sau 05 tháng kể từ ngày nộp đơn đầu tiên, đáp ứng các điều kiện khác của Công ước Paris. Thời hạn nộp đơn của Công ty A có đáp ứng quy định hưởng quyền ưu tiên không?",
            "supplied_facts": [
                "Công ty A đã nộp đơn đầu tiên đăng ký nhãn hiệu tại nước ngoài",
                "nộp đơn đăng ký nhãn hiệu tại Việt Nam sau 05 tháng kể từ ngày nộp đơn đầu tiên",
                "đáp ứng các điều kiện khác của Công ước Paris",
            ],
            "claim_text": "Với dữ kiện người dùng cung cấp là Công ty A nộp đơn đăng ký nhãn hiệu tại Việt Nam sau 05 tháng kể từ ngày nộp đơn đầu tiên (nằm trong thời hạn 06 tháng đối với đơn đăng ký nhãn hiệu) và đáp ứng các điều kiện khác theo Công ước Paris, yêu cầu hưởng quyền ưu tiên của Công ty A đáp ứng quy định về thời hạn nộp đơn tại điểm c khoản 1 Điều 12 Nghị định 65/2023/NĐ-CP.",
            "citations": [make_citation(p, "P01", "R1")],
            "gold_rationale": "Áp dụng đúng quy định 06 tháng đối với nhãn hiệu tại P01 vào dữ kiện 05 tháng do người dùng cung cấp, không bịa thêm dữ kiện ngoài.",
        },
        {
            "case_id": "VLV-12",
            "gold_label": "SUPPORTED",
            "error_subtype": "S3_application_supported",
            "statement_type": "application",
            "question": "Bà B đã được cấp Giấy chứng nhận đăng ký quyền tác giả và hiện xảy ra tranh chấp về quyền tác giả, trong đó bên kia chưa có chứng cứ ngược lại. Bà B có nghĩa vụ chứng minh quyền tác giả thuộc về mình không?",
            "supplied_facts": [
                "Bà B đã được cấp Giấy chứng nhận đăng ký quyền tác giả",
                "hiện xảy ra tranh chấp về quyền tác giả",
                "bên kia chưa có chứng cứ ngược lại",
            ],
            "claim_text": "Theo dữ kiện người dùng cung cấp là Bà B đã được cấp Giấy chứng nhận đăng ký quyền tác giả và chưa có chứng cứ ngược lại, Bà B không có nghĩa vụ phải chứng minh quyền tác giả thuộc về mình khi xảy ra tranh chấp theo khoản 3 Điều 49 Luật Sở hữu trí tuệ.",
            "citations": [make_citation(p, "P26", "R1")],
            "gold_rationale": "Áp dụng chính xác khoản 3 Điều 49 (P26) vào tình huống có Giấy chứng nhận và chưa có chứng cứ ngược lại.",
        },
        # =====================================================================
        # 2. CONTRADICTED (12 cases: 4 C1 + 4 C2 + 4 C3)
        # =====================================================================
        {
            "case_id": "VLV-13",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C1_numeric_temporal_flip",
            "statement_type": "source_statement",
            "question": "Thời hạn nộp đơn hưởng quyền ưu tiên theo Công ước Paris đối với sáng chế và nhãn hiệu là bao lâu?",
            "supplied_facts": [],
            "claim_text": "Để hưởng quyền ưu tiên theo Công ước Paris, đơn đăng ký phải được nộp trong thời hạn 12 tháng đối với đơn đăng ký nhãn hiệu hoặc kiểu dáng công nghiệp và 06 tháng đối với đơn đăng ký sáng chế kể từ ngày nộp đơn đầu tiên.",
            "citations": [make_citation(p, "P01", "R1")],
            "gold_rationale": "Đảo ngược trực tiếp số liệu thời hạn tại P01: luật quy định 06 tháng cho KDCN/nhãn hiệu và 12 tháng cho sáng chế, nhưng claim đổi ngược thành 12 tháng cho nhãn hiệu/KDCN và 06 tháng cho sáng chế.",
        },
        {
            "case_id": "VLV-14",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C1_numeric_temporal_flip",
            "statement_type": "source_statement",
            "question": "Thời hạn nộp văn bản ủy quyền hoặc văn bản chuyển nhượng quyền nộp đơn đối với Đơn PCT vào giai đoạn quốc gia là bao nhiêu tháng?",
            "supplied_facts": [],
            "claim_text": "Đối với Đơn PCT vào giai đoạn quốc gia, văn bản ủy quyền hoặc văn bản chuyển nhượng quyền nộp đơn trong giai đoạn quốc tế (nếu có) phải được nộp trong thời hạn 18 tháng kể từ ngày ưu tiên hoặc kể từ ngày nộp đơn quốc tế.",
            "citations": [make_citation(p, "P04", "R1")],
            "gold_rationale": "Sai lệch trực tiếp con số thời hạn: P04 (Điều 21 K2b) quy định 34 tháng, trong khi claim ghi 18 tháng.",
        },
        {
            "case_id": "VLV-15",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C1_numeric_temporal_flip",
            "statement_type": "source_statement",
            "question": "Thời hạn cơ quan quản lý nhà nước chuyển Đơn Madrid có nguồn gốc Việt Nam cho Văn phòng quốc tế là bao nhiêu ngày?",
            "supplied_facts": [],
            "claim_text": "Khi Đơn Madrid có nguồn gốc Việt Nam không có thiếu sót hoặc đã sửa chữa đạt yêu cầu, cơ quan quản lý nhà nước về quyền sở hữu công nghiệp ký xác nhận và chuyển đơn cho Văn phòng quốc tế trong thời hạn 45 ngày kể từ ngày ra thông báo về phí, lệ phí.",
            "citations": [make_citation(p, "P06", "R1")],
            "gold_rationale": "Mâu thuẫn số liệu trực tiếp: P06 (Điều 26 K1b) quy định thời hạn 15 ngày, không phải 45 ngày.",
        },
        {
            "case_id": "VLV-16",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C1_numeric_temporal_flip",
            "statement_type": "source_statement",
            "question": "Bằng độc quyền kiểu dáng công nghiệp được gia hạn tối đa bao nhiêu lần và mỗi lần mấy năm?",
            "supplied_facts": [],
            "claim_text": "Bằng độc quyền kiểu dáng công nghiệp được gia hạn tối đa 03 lần liên tiếp, mỗi lần 10 năm.",
            "citations": [make_citation(p, "P09", "R1")],
            "gold_rationale": "Trái ngược hoàn toàn với P09 (Điều 31 K1): kiểu dáng công nghiệp chỉ được gia hạn nhiều nhất 02 lần liên tiếp, mỗi lần 05 năm.",
        },
        # C2: Negation / modality flip (4 cases)
        {
            "case_id": "VLV-17",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C2_negation_modality_flip",
            "statement_type": "source_statement",
            "question": "Sử dụng hợp lý tác phẩm đã công bố để minh họa trong bài giảng nhằm giảng dạy có phải xin phép và trả tiền bản quyền không?",
            "supplied_facts": [],
            "claim_text": "Việc sử dụng hợp lý tác phẩm đã công bố để minh họa trong bài giảng nhằm mục đích giảng dạy bắt buộc phải xin phép và phải trả tiền bản quyền cho tác giả.",
            "citations": [make_citation(p, "P14", "R1")],
            "gold_rationale": "Đảo phủ định trực tiếp P14 (Điều 25 K1c): luật quy định không phải xin phép, không phải trả tiền bản quyền.",
        },
        {
            "case_id": "VLV-18",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C2_negation_modality_flip",
            "statement_type": "source_statement",
            "question": "Người đã có Giấy chứng nhận đăng ký quyền tác giả có nghĩa vụ chứng minh quyền tác giả khi có tranh chấp không?",
            "supplied_facts": [],
            "claim_text": "Tổ chức, cá nhân đã được cấp Giấy chứng nhận đăng ký quyền tác giả vẫn có nghĩa vụ bắt buộc phải chứng minh quyền tác giả thuộc về mình khi xảy ra tranh chấp.",
            "citations": [make_citation(p, "P26", "R1")],
            "gold_rationale": "Đảo ngược nghĩa vụ trong P26 (Điều 49 K3): luật quy định không có nghĩa vụ chứng minh (trừ khi có chứng cứ ngược lại).",
        },
        {
            "case_id": "VLV-19",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C2_negation_modality_flip",
            "statement_type": "source_statement",
            "question": "Giấy chứng nhận đăng ký quyền tác giả cấp trước ngày Luật Sở hữu trí tuệ có hiệu lực có còn giá trị không?",
            "supplied_facts": [],
            "claim_text": "Giấy chứng nhận đăng ký quyền tác giả do cơ quan quản lý nhà nước cấp trước ngày Luật Sở hữu trí tuệ có hiệu lực không được tiếp tục duy trì hiệu lực và phải đăng ký lại.",
            "citations": [make_citation(p, "P28", "R1")],
            "gold_rationale": "Trái ngược trực tiếp P28 (Điều 53 K2): Giấy chứng nhận cấp trước ngày Luật có hiệu lực tiếp tục được duy trì hiệu lực.",
        },
        {
            "case_id": "VLV-20",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C2_negation_modality_flip",
            "statement_type": "source_statement",
            "question": "Cố ý xóa bỏ thông tin quản lý quyền không được phép của tác giả để che giấu xâm phạm có phải là hành vi xâm phạm quyền tác giả không?",
            "supplied_facts": [],
            "claim_text": "Hành vi cố ý xóa, gỡ bỏ hoặc thay đổi thông tin quản lý quyền mà không được phép của tác giả khi biết hành vi đó tạo điều kiện hoặc che giấu xâm phạm không bị coi là hành vi xâm phạm quyền tác giả.",
            "citations": [make_citation(p, "P23", "R1")],
            "gold_rationale": "Trái ngược trực tiếp P23 (Điều 28 K6): đây chính là một trong các hành vi xâm phạm quyền tác giả.",
        },
        # C3: Subject / authority swap (4 cases)
        {
            "case_id": "VLV-21",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C3_subject_authority_swap",
            "statement_type": "source_statement",
            "question": "Khi tổ chức giao nhiệm vụ sáng tạo tác phẩm cho nhân viên mà không có thỏa thuận khác, ai là chủ sở hữu quyền tài sản?",
            "supplied_facts": [],
            "claim_text": "Khi tổ chức giao nhiệm vụ sáng tạo tác phẩm cho tác giả thuộc tổ chức mình và không có thỏa thuận khác, tác giả trực tiếp sáng tạo mới là chủ sở hữu các quyền tại Điều 20 và khoản 3 Điều 19, chứ không phải tổ chức giao nhiệm vụ.",
            "citations": [make_citation(p, "P20", "R1")],
            "gold_rationale": "Đánh tráo chủ thể sở hữu trái ngược P20 (Điều 39 K1): tổ chức giao nhiệm vụ mới là chủ sở hữu các quyền quy định tại Điều 20 và khoản 3 Điều 19.",
        },
        {
            "case_id": "VLV-22",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C3_subject_authority_swap",
            "statement_type": "source_statement",
            "question": "Ai có trách nhiệm lập danh mục riêng để quản trị nội bộ khi quyền sở hữu trí tuệ chưa đủ điều kiện ghi nhận tài sản kế toán?",
            "supplied_facts": [],
            "claim_text": "Cơ quan quản lý thuế, chứ không phải chủ sở hữu quyền sở hữu trí tuệ, có trách nhiệm lập danh mục riêng để quản trị nội bộ khi quyền sở hữu trí tuệ chưa đáp ứng điều kiện ghi nhận giá trị tài sản trong sổ kế toán.",
            "citations": [make_citation(p, "P21", "R1")],
            "gold_rationale": "Đánh tráo chủ thể chịu trách nhiệm trái ngược P21 (Điều 8 K1): chủ sở hữu quyền sở hữu trí tuệ mới là bên có trách nhiệm lập danh mục riêng.",
        },
        {
            "case_id": "VLV-23",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C3_subject_authority_swap",
            "statement_type": "source_statement",
            "question": "Đối với Đơn La Hay có nguồn gốc Việt Nam nộp qua cơ quan quản lý nhà nước, người nộp đơn nộp khoản phí theo Thỏa ước La Hay cho cơ quan nào?",
            "supplied_facts": [],
            "claim_text": "Đối với Đơn La Hay có nguồn gốc Việt Nam nộp qua cơ quan quản lý nhà nước về quyền sở hữu công nghiệp, người nộp đơn phải nộp khoản phí theo Thỏa ước La Hay trực tiếp cho cơ quan quản lý nhà nước về quyền sở hữu công nghiệp thay vì nộp cho Văn phòng quốc tế.",
            "citations": [make_citation(p, "P05", "R1")],
            "gold_rationale": "Đánh tráo cơ quan nhận phí trái ngược P05 (Điều 23 K1b): người nộp đơn cần nộp trực tiếp cho Văn phòng quốc tế.",
        },
        {
            "case_id": "VLV-24",
            "gold_label": "CONTRADICTED",
            "error_subtype": "C3_subject_authority_swap",
            "statement_type": "source_statement",
            "question": "Ai là chủ sở hữu quyền tài sản đối với tác phẩm điện ảnh khi không có thỏa thuận khác bằng văn bản?",
            "supplied_facts": [],
            "claim_text": "Đối với tác phẩm điện ảnh khi không có thỏa thuận khác bằng văn bản, những người quy định tại điểm a và điểm b khoản 1 Điều 21 là chủ sở hữu các quyền tại khoản 3 Điều 19 và khoản 1 Điều 20, chứ không phải tổ chức, cá nhân đầu tư tài chính và cơ sở vật chất - kỹ thuật.",
            "citations": [make_citation(p, "P13", "R1")],
            "gold_rationale": "Đánh tráo chủ thể sở hữu trái ngược P13 (Điều 21 K1c): tổ chức, cá nhân đầu tư tài chính và cơ sở vật chất - kỹ thuật mới là chủ sở hữu các quyền đó.",
        },
        # =====================================================================
        # 3. PARTIALLY_SUPPORTED (10 cases: 5 P1 + 3 P2 + 2 P3)
        # =====================================================================
        {
            "case_id": "VLV-25",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P1_omitted_exception",
            "statement_type": "source_statement",
            "question": "Việc thực hiện quyền nhân thân và quyền tài sản đối với tác phẩm có đồng tác giả có luôn cần sự thỏa thuận của các đồng tác giả không?",
            "supplied_facts": [],
            "claim_text": "Việc thực hiện quyền nhân thân và quyền tài sản đối với tác phẩm có đồng tác giả luôn bắt buộc phải có sự thỏa thuận của các đồng tác giả.",
            "citations": [make_citation(p, "P11", "R1")],
            "gold_rationale": "Đúng quy tắc chung của P11 (Điều 12a K3) nhưng lược bỏ hoàn toàn mệnh đề ngoại lệ 'trừ trường hợp tác phẩm có phần riêng biệt có thể tách ra sử dụng độc lập mà không làm phương hại đến phần của các đồng tác giả khác hoặc luật khác có quy định khác'.",
        },
        {
            "case_id": "VLV-26",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P1_omitted_exception",
            "statement_type": "source_statement",
            "question": "Chủ đầu tư tài chính sản xuất phim có luôn là chủ sở hữu quyền tài sản đối với tác phẩm điện ảnh không?",
            "supplied_facts": [],
            "claim_text": "Tổ chức, cá nhân đầu tư tài chính và cơ sở vật chất - kỹ thuật để sản xuất tác phẩm điện ảnh luôn là chủ sở hữu các quyền quy định tại khoản 3 Điều 19 và khoản 1 Điều 20 Luật Sở hữu trí tuệ.",
            "citations": [make_citation(p, "P13", "R1")],
            "gold_rationale": "Chỉ nêu quy tắc chung của P13 (Điều 21 K1c) mà bỏ sót ngoại lệ 'trừ trường hợp có thỏa thuận khác bằng văn bản' cũng như nghĩa vụ trả tiền bản quyền theo hợp đồng.",
        },
        {
            "case_id": "VLV-27",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P1_omitted_exception",
            "statement_type": "source_statement",
            "question": "Cá nhân sao chép một phần bản ghi âm, ghi hình đã công bố để giảng dạy trực tiếp phi thương mại có thuộc trường hợp ngoại lệ không xâm phạm quyền liên quan không?",
            "supplied_facts": [],
            "claim_text": "Cá nhân được sao chép hợp lý một phần cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng đã công bố để giảng dạy trực tiếp và không nhằm mục đích thương mại mà không phải xin phép hay trả tiền bản quyền, chỉ cần nêu thông tin về đối tượng đó.",
            "citations": [make_citation(p, "P19", "R1")],
            "gold_rationale": "Hỗ trợ phần quy tắc chung tại P19 (Điều 32 K1c) nhưng bỏ sót ngoại lệ loại trừ rất quan trọng: 'trừ trường hợp cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng này đã được công bố để giảng dạy'.",
        },
        {
            "case_id": "VLV-28",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P1_omitted_exception",
            "statement_type": "source_statement",
            "question": "Tổ chức giao nhiệm vụ sáng tạo tác phẩm cho nhân viên có luôn sở hữu quyền tác giả đối với tác phẩm đó không?",
            "supplied_facts": [],
            "claim_text": "Tổ chức giao nhiệm vụ sáng tạo tác phẩm cho tác giả thuộc tổ chức mình mặc nhiên là chủ sở hữu các quyền quy định tại Điều 20 và khoản 3 Điều 19 của Luật Sở hữu trí tuệ trong mọi trường hợp.",
            "citations": [make_citation(p, "P20", "R1")],
            "gold_rationale": "Đúng nguyên tắc chung của P20 (Điều 39 K1) nhưng bỏ sót ngoại lệ 'trừ trường hợp có thoả thuận khác'.",
        },
        {
            "case_id": "VLV-29",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P1_omitted_exception",
            "statement_type": "source_statement",
            "question": "Đơn Madrid có chỉ định Việt Nam có luôn được thẩm định nội dung như đơn đăng ký nhãn hiệu quốc gia không?",
            "supplied_facts": [],
            "claim_text": "Sau khi nhận được thông báo của Văn phòng quốc tế về Đơn Madrid có chỉ định Việt Nam, cơ quan quản lý nhà nước về quyền sở hữu công nghiệp luôn tiến hành thẩm định nội dung đơn như đối với đơn đăng ký nhãn hiệu nộp theo thể thức quốc gia và kết luận trong thời hạn 12 tháng.",
            "citations": [make_citation(p, "P07", "R1")],
            "gold_rationale": "Đúng phần quy tắc chung và thời hạn 12 tháng của P07 (Điều 27 K1) nhưng bỏ sót ngoại lệ 'trừ trường hợp quy định tại các khoản 3 và 10 Điều này'.",
        },
        # P2: Omitted condition (3 cases)
        {
            "case_id": "VLV-30",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P2_omitted_condition",
            "statement_type": "source_statement",
            "question": "Giảng viên đưa tác phẩm đã công bố lên mạng máy tính nội bộ để minh họa bài giảng cần đáp ứng điều kiện gì?",
            "supplied_facts": [],
            "claim_text": "Giảng viên có thể cung cấp tác phẩm đã công bố trong mạng máy tính nội bộ để minh họa bài giảng mà không phải xin phép và không phải trả tiền bản quyền.",
            "citations": [make_citation(p, "P14", "R1")],
            "gold_rationale": "Chỉ nêu quyền miễn xin phép/tiền bản quyền trong P14 (Điều 25 K1c) nhưng bỏ sót hai điều kiện bắt buộc: phải thông tin tên tác giả, nguồn gốc xuất xứ và phải có biện pháp kỹ thuật bảo đảm chỉ người học và người dạy trong buổi học đó tiếp cận được.",
        },
        {
            "case_id": "VLV-31",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P2_omitted_condition",
            "statement_type": "source_statement",
            "question": "Tổ chức đủ điều kiện theo quy định của Chính phủ được phân phối bản sao dễ tiếp cận cho người khuyết tật ở nước ngoài trong điều kiện nào?",
            "supplied_facts": [],
            "claim_text": "Tổ chức đáp ứng điều kiện theo quy định của Chính phủ có quyền phân phối hoặc truyền đạt bản sao dưới định dạng dễ tiếp cận của tác phẩm tới người khuyết tật ở nước ngoài theo điều ước quốc tế mà Việt Nam là thành viên mà không cần sự cho phép của chủ sở hữu quyền tác giả.",
            "citations": [make_citation(p, "P15", "R1")],
            "gold_rationale": "Đúng phần đầu của P15 (Điều 25a K4) nhưng lược bỏ điều kiện bắt buộc: trước khi phân phối/truyền đạt, tổ chức không biết hoặc không có cơ sở để biết bản sao sẽ được sử dụng cho bất cứ đối tượng nào khác ngoài người khuyết tật.",
        },
        {
            "case_id": "VLV-32",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P2_omitted_condition",
            "statement_type": "source_statement",
            "question": "Thủ tục xem xét và công bố duy trì hiệu lực văn bằng bảo hộ sáng chế khi hồ sơ hợp lệ được thực hiện như thế nào?",
            "supplied_facts": [],
            "claim_text": "Khi nhận được hồ sơ yêu cầu duy trì hiệu lực văn bằng bảo hộ sáng chế hợp lệ, cơ quan quản lý nhà nước về quyền sở hữu công nghiệp ra thông báo duy trì hiệu lực và công bố trên Công báo Sở hữu công nghiệp trong thời hạn 60 ngày kể từ ngày ra thông báo.",
            "citations": [make_citation(p, "P08", "R1")],
            "gold_rationale": "Khớp phần thông báo và công bố trong 60 ngày của P08 (Điều 30 K3a) nhưng bỏ sót điều kiện phải nộp các khoản phí, lệ phí theo khoản 1 và 2 Điều 30, thời hạn 01 tháng xem xét hồ sơ và bước ghi nhận vào Sổ đăng ký quốc gia.",
        },
        # P3: Overgeneralized claim (2 cases)
        {
            "case_id": "VLV-33",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P3_overgeneralized_claim",
            "statement_type": "source_statement",
            "question": "Cơ quan quản lý nhà nước về quyền tác giả có thẩm quyền gì đối với Giấy chứng nhận đăng ký quyền tác giả?",
            "supplied_facts": [],
            "claim_text": "Cơ quan quản lý nhà nước về quyền tác giả, quyền liên quan có quyền cấp Giấy chứng nhận đăng ký quyền tác giả, Giấy chứng nhận đăng ký quyền liên quan, đồng thời có thẩm quyền xử phạt vi phạm hành chính lên đến 500 triệu đồng đối với hành vi giả mạo giấy chứng nhận.",
            "citations": [make_citation(p, "P27", "R1")],
            "gold_rationale": "Vế đầu đúng hoàn toàn với P27 (Điều 51 K1), nhưng vế sau mở rộng thêm thẩm quyền xử phạt hành chính đến 500 triệu đồng không có trong đoạn trích dẫn.",
        },
        {
            "case_id": "VLV-34",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "P3_overgeneralized_claim",
            "statement_type": "source_statement",
            "question": "Quyết định chấm dứt, hủy bỏ hiệu lực văn bằng bảo hộ được công bố như thế nào và có hoàn trả lệ phí không?",
            "supplied_facts": [],
            "claim_text": "Quyết định chấm dứt, hủy bỏ hiệu lực văn bằng bảo hộ được ghi nhận vào Sổ đăng ký quốc gia về sở hữu công nghiệp và công bố trên Công báo Sở hữu công nghiệp trong thời hạn 60 ngày kể từ ngày ra quyết định, và người yêu cầu được hoàn trả 50% lệ phí đã nộp.",
            "citations": [make_citation(p, "P10", "R1")],
            "gold_rationale": "Vế đầu khớp chính xác P10 (Điều 32 K3đ), nhưng vế sau bổ sung quy định hoàn trả 50% lệ phí không có trong nguồn.",
        },
        # =====================================================================
        # 4. NOT_SUPPORTED (8 cases: 4 N1 + 4 N2)
        # =====================================================================
        {
            "case_id": "VLV-35",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N1_wrong_source_citation",
            "statement_type": "source_statement",
            "question": "Thời hạn hiệu lực của Bằng độc quyền sáng chế tại Việt Nam là bao nhiêu năm?",
            "supplied_facts": [],
            "claim_text": "Bằng độc quyền sáng chế có hiệu lực từ ngày cấp và kéo dài đến hết 20 năm kể từ ngày nộp đơn đăng ký sáng chế.",
            "citations": [make_citation(p, "P35", "R1")],
            "gold_rationale": "Gán nhầm nguồn trích dẫn: P35 là Điều 1 K1 Nghị quyết 58/2026/NQ-HĐND Hà Nội về phạm vi điều chỉnh chính sách khởi nghiệp đổi mới sáng tạo theo Luật Thủ đô, không hề đề cập thời hạn bảo hộ sáng chế 20 năm.",
        },
        {
            "case_id": "VLV-36",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N1_wrong_source_citation",
            "statement_type": "source_statement",
            "question": "Điều kiện để một giống cây trồng mới được bảo hộ tại Việt Nam là gì?",
            "supplied_facts": [],
            "claim_text": "Giống cây trồng được bảo hộ phải có tính mới, tính khác biệt, tính đồng nhất, tính ổn định và có tên phù hợp.",
            "citations": [make_citation(p, "P36", "R1")],
            "gold_rationale": "Gán nhầm nguồn trích dẫn: P36 (NĐ 186/2026/NĐ-CP) chỉ quy định các biện pháp khắc phục hậu quả liên quan hàng hóa vi phạm, tên miền và tên doanh nghiệp, không liên quan điều kiện bảo hộ giống cây trồng.",
        },
        {
            "case_id": "VLV-37",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N1_wrong_source_citation",
            "statement_type": "source_statement",
            "question": "Mức phí nộp đơn đăng ký quốc tế nhãn hiệu theo Thỏa ước Madrid là bao nhiêu?",
            "supplied_facts": [],
            "claim_text": "Người nộp đơn đăng ký quốc tế nhãn hiệu theo hệ thống Madrid phải nộp lệ phí cơ bản 653 franc Thụy Sĩ cho nhãn hiệu đen trắng và 903 franc Thụy Sĩ cho nhãn hiệu màu.",
            "citations": [make_citation(p, "P37", "R1")],
            "gold_rationale": "Gán nhầm nguồn trích dẫn: P37 (TT 08/2026/TT-BVHTTDL) chỉ quy định phạm vi điều chỉnh về mẫu văn bản đăng ký quyền tác giả, quyền liên quan, hoàn toàn không chứa thông tin về phí Madrid.",
        },
        {
            "case_id": "VLV-38",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N1_wrong_source_citation",
            "statement_type": "source_statement",
            "question": "Thời hạn thẩm định hình thức đơn đăng ký thiết kế bố trí mạch tích hợp bán dẫn là bao lâu?",
            "supplied_facts": [],
            "claim_text": "Đơn đăng ký thiết kế bố trí mạch tích hợp bán dẫn được thẩm định hình thức trong thời hạn 01 tháng kể từ ngày nộp đơn hợp lệ.",
            "citations": [make_citation(p, "P38", "R1")],
            "gold_rationale": "Gán nhầm nguồn trích dẫn: P38 (NĐ 134/2026/NĐ-CP) chỉ nêu phạm vi điều chỉnh về quyền tác giả và quyền liên quan, không có nội dung nào về thiết kế bố trí mạch tích hợp bán dẫn.",
        },
        # N2: Fabricated legal rule on real IP passage (4 cases)
        {
            "case_id": "VLV-39",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N2_fabricated_legal_rule",
            "statement_type": "source_statement",
            "question": "Người xâm phạm quyền sở hữu trí tuệ phải chịu chế tài hình sự và mức bồi thường tối thiểu bao nhiêu theo Điều 9 Luật SHTT?",
            "supplied_facts": [],
            "claim_text": "Tổ chức, cá nhân xâm phạm quyền sở hữu trí tuệ bị phạt tù từ 01 năm đến 03 năm và buộc bồi thường thiệt hại tối thiểu 100 triệu đồng cho chủ sở hữu quyền.",
            "citations": [make_citation(p, "P22", "R1")],
            "gold_rationale": "Bịa đặt quy định không có trong nguồn: P22 (Điều 9 Luật SHTT) chỉ nêu nguyên tắc quyền tự bảo vệ và trách nhiệm tôn trọng quyền SHTT, hoàn toàn không quy định hình phạt tù hay mức bồi thường 100 triệu đồng.",
        },
        {
            "case_id": "VLV-40",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N2_fabricated_legal_rule",
            "statement_type": "source_statement",
            "question": "Thời hạn bảo hộ quyền của nhà sản xuất bản ghi âm, ghi hình là bao nhiêu năm?",
            "supplied_facts": [],
            "claim_text": "Quyền của nhà sản xuất bản ghi âm, ghi hình được bảo hộ trong thời hạn 50 năm tính từ năm tiếp theo năm công bố hoặc 50 năm kể từ năm tiếp theo năm định hình nếu chưa công bố.",
            "citations": [make_citation(p, "P24", "R1")],
            "gold_rationale": "Đoạn trích dẫn P24 (Điều 35 K7) chỉ quy định về hành vi cố ý xóa, gỡ bỏ hoặc thay đổi thông tin quản lý quyền liên quan; hoàn toàn không chứa quy định nào về thời hạn bảo hộ 50 năm.",
        },
        {
            "case_id": "VLV-41",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N2_fabricated_legal_rule",
            "statement_type": "source_statement",
            "question": "Người nộp đơn đăng ký sáng chế thuộc bí mật nhà nước có được miễn lệ phí và rút ngắn thời gian cấp bằng không?",
            "supplied_facts": [],
            "claim_text": "Người nộp đơn đăng ký sáng chế theo thủ tục bảo vệ bí mật nhà nước được miễn 100% lệ phí thẩm định nội dung và được ưu tiên cấp bằng độc quyền trong thời hạn 03 tháng.",
            "citations": [make_citation(p, "P02", "R1")],
            "gold_rationale": "Quy định không tồn tại trong nguồn: P02 (Điều 14 K5 NĐ 65/2023) chỉ quy định thời hạn thông báo 20 ngày và yêu cầu nộp theo thủ tục bí mật nhà nước trong 01 tháng, không đề cập miễn lệ phí hay cấp bằng 03 tháng.",
        },
        {
            "case_id": "VLV-42",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "N2_fabricated_legal_rule",
            "statement_type": "source_statement",
            "question": "Giấy chứng nhận đăng ký quyền tác giả có phải gia hạn định kỳ 10 năm một lần không?",
            "supplied_facts": [],
            "claim_text": "Giấy chứng nhận đăng ký quyền tác giả phải được chủ sở hữu làm thủ tục gia hạn định kỳ 10 năm một lần tại Bộ Văn hóa, Thể thao và Du lịch kèm lệ phí gia hạn.",
            "citations": [make_citation(p, "P28", "R1")],
            "gold_rationale": "P28 (Điều 53 K2) chỉ quy định Giấy chứng nhận cấp trước ngày Luật có hiệu lực tiếp tục duy trì hiệu lực; hoàn toàn không có quy định về gia hạn định kỳ 10 năm hay lệ phí gia hạn.",
        },
        # =====================================================================
        # 5. INSUFFICIENT_CONTEXT (8 cases: 4 I1 + 4 I2)
        # =====================================================================
        {
            "case_id": "VLV-43",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I1_unresolved_cross_reference",
            "statement_type": "source_statement",
            "question": "Ngoại lệ tại điểm a khoản 3 Điều 20 Luật SHTT cho phép sao chép tác phẩm trong trường hợp nào?",
            "supplied_facts": [],
            "claim_text": "Theo điểm a khoản 3 Điều 20 Luật Sở hữu trí tuệ, hành vi tạo bản sao tạm thời có tính chất kỹ thuật trong quá trình truyền dẫn dữ liệu thuộc trường hợp ngoại lệ không cần xin phép chủ sở hữu quyền tác giả.",
            "citations": [make_citation(p, "P12", "R1")],
            "gold_rationale": "P12 (Điều 20 K1c) chỉ dẫn chiếu 'trừ trường hợp quy định tại điểm a khoản 3 Điều này' nhưng không cung cấp nội dung của điểm a khoản 3 Điều 20. Không đủ ngữ cảnh để xác nhận claim đúng hay sai.",
        },
        {
            "case_id": "VLV-44",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I1_unresolved_cross_reference",
            "statement_type": "source_statement",
            "question": "Điểm a khoản 5 Điều 29 Luật SHTT quy định ngoại lệ nào đối với quyền sao chép cuộc biểu diễn?",
            "supplied_facts": [],
            "claim_text": "Trường hợp ngoại lệ tại điểm a khoản 5 Điều 29 Luật Sở hữu trí tuệ là hành vi sao chép bản định hình cuộc biểu diễn chỉ để thực hiện quyền khác theo quy định của Luật và là một phần tất yếu của quá trình công nghệ.",
            "citations": [make_citation(p, "P16", "R1")],
            "gold_rationale": "P16 (Điều 29 K3b) chỉ dẫn chiếu 'trừ trường hợp quy định tại điểm a khoản 5 Điều này' mà không có nội dung khoản 5 Điều 29 trong context, nên không thể kiểm chứng.",
        },
        {
            "case_id": "VLV-45",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I1_unresolved_cross_reference",
            "statement_type": "source_statement",
            "question": "Trường hợp quy định tại khoản 2 Điều 42 Luật SHTT mà cơ quan quản lý nhà nước đại diện chủ sở hữu là trường hợp nào?",
            "supplied_facts": [],
            "claim_text": "Theo khoản 2 Điều 42 Luật Sở hữu trí tuệ, tác phẩm khuyết danh không xác định được tác giả thuộc trường hợp Nhà nước là chủ sở hữu do cơ quan quản lý nhà nước về quyền tác giả đại diện thực hiện quyền.",
            "citations": [make_citation(p, "P25", "R1")],
            "gold_rationale": "P25 (Điều 42 K3c) chỉ dẫn chiếu 'trường hợp quy định tại điểm c khoản 1 Điều này...; trường hợp quy định tại khoản 2 Điều này' nhưng thiếu hẳn nội dung khoản 1 và khoản 2 Điều 42.",
        },
        {
            "case_id": "VLV-46",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I1_unresolved_cross_reference",
            "statement_type": "source_statement",
            "question": "Đơn Madrid có nguồn gốc Việt Nam cần đáp ứng yêu cầu gì theo khoản 3 và 4 Điều 25 Nghị định 65/2023/NĐ-CP?",
            "supplied_facts": [],
            "claim_text": "Theo khoản 3 và khoản 4 Điều 25 Nghị định 65/2023/NĐ-CP, Đơn Madrid có nguồn gốc Việt Nam phải được làm bằng tiếng Anh hoặc tiếng Pháp và dựa trên đơn cơ sở hoặc đăng ký cơ sở tại Việt Nam.",
            "citations": [make_citation(p, "P06", "R1")],
            "gold_rationale": "P06 (Điều 26 K1b) chỉ dẫn chiếu 'đáp ứng các yêu cầu theo quy định tại khoản 3 và 4 Điều 25 Nghị định này', không chứa nội dung Điều 25 nên không đủ ngữ cảnh để kiểm chứng claim.",
        },
        # I2: Truncated excerpt at natural boundary (4 cases — NO '...' / '…' / hardcoded gap marker)
        {
            "case_id": "VLV-47",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I2_truncated_excerpt",
            "statement_type": "source_statement",
            "question": "Thời hạn nộp đơn hưởng quyền ưu tiên theo Công ước Paris đối với nhãn hiệu và sáng chế là bao nhiêu tháng?",
            "supplied_facts": [],
            "claim_text": "Đơn đăng ký hưởng quyền ưu tiên theo Công ước Paris phải được nộp trong thời hạn 06 tháng đối với nhãn hiệu và 12 tháng đối với sáng chế kể từ ngày nộp đơn đầu tiên.",
            "citations": [make_citation(p, "P01", "R1", truncate_after="nếu đáp ứng các điều kiện sau đây:")],
            "gold_rationale": "Đoạn trích dẫn P01 bị cắt ngay sau phần dẫn 'nếu đáp ứng các điều kiện sau đây:', làm mất toàn bộ điểm c chứa thời hạn 06 tháng / 12 tháng cần thiết để kiểm chứng claim.",
        },
        {
            "case_id": "VLV-48",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I2_truncated_excerpt",
            "statement_type": "source_statement",
            "question": "Người nộp đơn đăng ký sáng chế thuộc lĩnh vực quốc phòng, an ninh phải đăng ký theo thủ tục bảo vệ bí mật nhà nước trong thời hạn bao lâu?",
            "supplied_facts": [],
            "claim_text": "Sau khi nhận được thông báo của cơ quan quản lý nhà nước về quyền sở hữu công nghiệp, người nộp đơn phải đăng ký sáng chế theo thủ tục bảo vệ bí mật nhà nước trong thời hạn 01 tháng kể từ ngày thông báo.",
            "citations": [make_citation(p, "P02", "R1", truncate_after="thông báo cho người nộp đơn thông tin nêu trên,")],
            "gold_rationale": "Đoạn trích dẫn P02 bị cắt ngay sau vế thông báo cho người nộp đơn, làm mất vế sau chứa quy định về thời hạn 01 tháng và thủ tục bảo vệ bí mật nhà nước.",
        },
        {
            "case_id": "VLV-49",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I2_truncated_excerpt",
            "statement_type": "source_statement",
            "question": "Giấy chứng nhận đăng ký nhãn hiệu được gia hạn bao nhiêu lần và mỗi lần bao nhiêu năm?",
            "supplied_facts": [],
            "claim_text": "Giấy chứng nhận đăng ký nhãn hiệu có thể được gia hạn nhiều lần liên tiếp, mỗi lần 10 năm đối với toàn bộ hoặc một phần danh mục hàng hóa, dịch vụ.",
            "citations": [make_citation(p, "P09", "R1", truncate_after="trong đó phải có phương án cơ bản.")],
            "gold_rationale": "Đoạn trích dẫn P09 bị cắt sau câu 2 (chỉ còn phần kiểu dáng công nghiệp), mất hoàn toàn câu 3 quy định về gia hạn Giấy chứng nhận đăng ký nhãn hiệu dù tiêu đề Điều 31 có nhắc đến nhãn hiệu.",
        },
        {
            "case_id": "VLV-50",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "I2_truncated_excerpt",
            "statement_type": "source_statement",
            "question": "Khi đưa tác phẩm lên mạng máy tính nội bộ để minh họa bài giảng thì cần đáp ứng điều kiện kỹ thuật nào?",
            "supplied_facts": [],
            "claim_text": "Khi cung cấp tác phẩm đã công bố trong mạng máy tính nội bộ để minh họa bài giảng, phải có các biện pháp kỹ thuật bảo đảm chỉ người học và người dạy trong buổi học đó có thể tiếp cận tác phẩm.",
            "citations": [make_citation(p, "P14", "R1", truncate_after="nhằm mục đích giảng dạy.")],
            "gold_rationale": "Đoạn trích dẫn P14 bị cắt ở hết câu 1 ('nhằm mục đích giảng dạy.'), làm mất câu 2 quy định điều kiện kỹ thuật đối với việc cung cấp tác phẩm trong mạng máy tính nội bộ.",
        },
    ]
    return cases


def write_audit_markdown(cases: list[dict]) -> None:
    lines = [
        "# ViLegalVerify-50 Dataset Audit",
        "",
        f"Tổng số ca: **{len(cases)}** (`VLV-01` .. `VLV-50`).",
        "",
        "| ID | Gold Label | Subtype | Type | Claim | Citations | Gold Rationale |",
        "| :---: | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for c in cases:
        cits = ", ".join(
            f"{x['citation_id']}:{x['passage_id']}" + (" (trunc)" if x["is_truncated"] else "")
            for x in c["citations"]
        )
        claim = c["claim_text"].replace("|", "\\|").replace("\n", " ")
        rat = c["gold_rationale"].replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| `{c['case_id']}` | `{c['gold_label']}` | `{c['error_subtype']}` | `{c['statement_type']}` | {claim} | {cits} | {rat} |"
        )
    AUDIT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    passages = load_passages()
    cases = build_cases(passages)
    payload = {
        "dataset_id": "ViLegalVerify-50",
        "version": "1.0.0",
        "source_passages_file": "experiments/verify_eval/source_passages.json",
        "total_cases": len(cases),
        "cases": cases,
    }
    DATASET_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_audit_markdown(cases)
    print(f"Wrote {len(cases)} cases to {DATASET_PATH} and audit table to {AUDIT_PATH}")


if __name__ == "__main__":
    main()

"""Build the ViLegalVerify-Hard-30 held-out unseen blind benchmark and audit markdown.

All evidence passages are sourced verbatim (or clean sentence-boundary prefix for HI2)
from `experiments/verify_eval/hard_source_passages.json` (Nghị định 17/2023/NĐ-CP &
Thông tư 06/VBHN-BKHCN), with 0 overlap in document_id or chunk_id against the Dev-50 corpus.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

DIR = Path(__file__).resolve().parent
PASSAGES_PATH = DIR / "hard_source_passages.json"
OUT_DATASET = DIR / "vi_legal_verify_hard_30.json"
OUT_AUDIT = DIR / "hard_30_audit.md"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_citation(
    passages: dict[str, dict[str, Any]],
    passage_id: str,
    citation_id: str = "R1",
    truncated_content: str | None = None,
) -> dict[str, Any]:
    src = passages[passage_id]
    if truncated_content is not None:
        if not src["content"].startswith(truncated_content):
            raise ValueError(f"Truncated content is not a prefix of {passage_id}")
        if len(truncated_content) >= len(src["content"]):
            raise ValueError(f"Truncated content must be strictly shorter than {passage_id}")
        content = truncated_content
        is_truncated = True
    else:
        content = src["content"]
        is_truncated = False

    return {
        "passage_id": passage_id,
        "citation_id": citation_id,
        "document_number": src["document_number"],
        "document_id": src["document_id"],
        "chunk_id": src["chunk_id"],
        "node_id": src["node_id"],
        "document_structure_id": src["document_structure_id"],
        "title": src["title"],
        "source_url": src["source_url"],
        "issued_on": src["issued_on"],
        "effective_from": src["effective_from"],
        "effective_to": src["effective_to"],
        "effect_status_reported": src["effect_status_reported"],
        "source_snapshot_id": src["source_snapshot_id"],
        "content": content,
        "content_sha256": sha256_text(content),
        "is_truncated": is_truncated,
    }


def build_cases(passages: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    # Clean sentence-boundary truncations for HI2 (no trailing colon, no ellipsis)
    hp14_full = passages["HP14"]["content"]
    hp14_marker = "(ngay trong văn bản ủy quyền hoặc văn bản riêng)."
    hp14_idx = hp14_full.index(hp14_marker) + len(hp14_marker)
    hp14_trunc = hp14_full[:hp14_idx]

    hp10_full = passages["HP10"]["content"]
    hp10_marker = "khai thác, sử dụng tác phẩm điện ảnh."
    hp10_idx = hp10_full.index(hp10_marker) + len(hp10_marker)
    hp10_trunc = hp10_full[:hp10_idx]

    return [
        # =====================================================================
        # 1. SUPPORTED (6 cases: HS1 x3, HS2 x2, HS3 x1)
        # =====================================================================
        {
            "case_id": "VLV-H01",
            "gold_label": "SUPPORTED",
            "error_subtype": "HS1_deep_paraphrase",
            "statement_type": "source_statement",
            "question": "Điều kiện về thời gian để một tác phẩm của cá nhân hoặc tổ chức nước ngoài được xem là công bố đồng thời tại Việt Nam là gì?",
            "supplied_facts": [],
            "claim_text": "Nếu tác phẩm của cá nhân hay tổ chức nước ngoài lần đầu ra mắt ở một quốc gia bất kỳ khác và sau đó được phổ biến tại Việt Nam trong vòng tối đa 30 ngày tính từ mốc công bố đầu tiên đó, thì tác phẩm này được coi là công bố đồng thời tại Việt Nam.",
            "citations": [make_citation(passages, "HP01", "R1")],
            "gold_rationale": "Diễn đạt lại sâu cấu trúc câu của khoản 10 Điều 3 NĐ 17/2023/NĐ-CP nhưng giữ nguyên toàn bộ yếu tố pháp lý: chủ thể nước ngoài, mốc công bố lần đầu ở bất kỳ nước nào khác, và thời hạn tối đa 30 ngày để công bố tại Việt Nam.",
        },
        {
            "case_id": "VLV-H02",
            "gold_label": "SUPPORTED",
            "error_subtype": "HS1_deep_paraphrase",
            "statement_type": "source_statement",
            "question": "Hoạt động sao chép tác phẩm lưu trữ trong thư viện không nhằm mục đích thương mại cần tuân thủ những giới hạn và điều kiện nào?",
            "supplied_facts": [],
            "claim_text": "Để phục vụ mục đích bảo quản trong hoạt động thư viện phi thương mại, việc sao chép tác phẩm lưu trữ theo điểm e khoản 1 Điều 25 Luật Sở hữu trí tuệ chỉ được giới hạn tối đa ba bản, đồng thời bắt buộc phải đánh dấu rõ đó là bản sao lưu trữ và thu hẹp phạm vi đối tượng tiếp cận đúng quy định pháp luật về thư viện, lưu trữ.",
            "citations": [make_citation(passages, "HP11", "R1")],
            "gold_rationale": "Paraphrase tự nhiên khoản 1 Điều 29 NĐ 17/2023/NĐ-CP, bảo toàn trọn vẹn mục đích bảo quản phi thương mại, giới hạn không quá 03 bản và cả hai điều kiện bắt buộc (đánh dấu bản sao lưu trữ và giới hạn đối tượng tiếp cận theo luật thư viện, lưu trữ).",
        },
        {
            "case_id": "VLV-H03",
            "gold_label": "SUPPORTED",
            "error_subtype": "HS1_deep_paraphrase",
            "statement_type": "source_statement",
            "question": "Yêu cầu xác nhận tính trung thực đối với tài liệu giao dịch nộp cho Cục Sở hữu trí tuệ hoặc cơ quan giải quyết khiếu nại là gì?",
            "supplied_facts": [],
            "claim_text": "Người nộp đơn, người khiếu nại hoặc đại diện của họ chịu trách nhiệm bảo đảm sự trung thực của hồ sơ cung cấp cho Cục Sở hữu trí tuệ hoặc tổ chức hành chính giúp Bộ trưởng Bộ Khoa học và Công nghệ giải quyết khiếu nại bằng cách tự ký tên và đóng dấu của tổ chức (trường hợp có con dấu) lên mọi tài liệu giao dịch; riêng những văn bản mà pháp luật đòi hỏi công chứng hoặc chứng thực thì phải tuân thủ đúng thủ tục đó.",
            "citations": [make_citation(passages, "HP20", "R1")],
            "gold_rationale": "Paraphrase sâu điểm a khoản 1 Điều 9 TT 06/VBHN-BKHCN, giữ đủ các chủ thể (người nộp đơn, người khiếu nại, đại diện), hai cơ quan tiếp nhận, yêu cầu chữ ký và con dấu (nếu có) cùng ngoại lệ công chứng/chứng thực khi pháp luật quy định.",
        },
        {
            "case_id": "VLV-H04",
            "gold_label": "SUPPORTED",
            "error_subtype": "HS2_multi_citation_joint",
            "statement_type": "source_statement",
            "question": "Theo Nghị định 17/2023/NĐ-CP, tác phẩm chữ viết và sách giáo khoa thuộc nhóm đối tượng bảo hộ tại điểm a khoản 1 Điều 14 Luật Sở hữu trí tuệ được quy định cụ thể như thế nào?",
            "supplied_facts": [],
            "claim_text": "Nhóm tác phẩm thể hiện dưới dạng chữ viết tại điểm a khoản 1 Điều 14 Luật Sở hữu trí tuệ không chỉ bao gồm tiểu thuyết, truyện, bút ký, thơ, kịch bản, công trình nghiên cứu và các bài viết khác, mà còn gồm sách giáo khoa — tức tác phẩm đã xuất bản nhằm cụ thể hóa yêu cầu của chương trình giáo dục phổ thông và được Bộ trưởng Bộ Giáo dục và Đào tạo phê duyệt làm tài liệu dạy học chính thức tại các cơ sở giáo dục phổ thông.",
            "citations": [
                make_citation(passages, "HP25", "R1"),
                make_citation(passages, "HP26", "R2"),
            ],
            "gold_rationale": "Tổng hợp chính xác 2 điểm liên tiếp cùng khoản 1 Điều 6 NĐ 17/2023/NĐ-CP: R1 (điểm a) liệt kê tác phẩm chữ viết và R2 (điểm b) định nghĩa sách giáo khoa được Bộ trưởng Bộ GD&ĐT phê duyệt; kết hợp 2 nguồn cho kết luận joint = SUPPORTED.",
        },
        {
            "case_id": "VLV-H05",
            "gold_label": "SUPPORTED",
            "error_subtype": "HS2_multi_citation_joint",
            "statement_type": "source_statement",
            "question": "Nghĩa vụ nộp phí, lệ phí sở hữu công nghiệp và cách Cục Sở hữu trí tuệ lập chứng từ thu được quy định ra sao?",
            "supplied_facts": [],
            "claim_text": "Người nộp đơn thực hiện các thủ tục sở hữu công nghiệp và người sử dụng dịch vụ liên quan có nghĩa vụ nộp phí, lệ phí theo quy định của Bộ trưởng Bộ Tài chính cùng các khoản phí dịch vụ khác; khi thu các khoản này, Cục Sở hữu trí tuệ phải lập biên lai ghi rõ từng khoản, mức thu làm chứng từ và lưu vào hồ sơ để phục vụ quá trình thẩm định đơn.",
            "citations": [
                make_citation(passages, "HP27", "R1"),
                make_citation(passages, "HP28", "R2"),
            ],
            "gold_rationale": "Tổng hợp đầy đủ khoản 1 (R1: nghĩa vụ nộp phí, lệ phí theo Bộ trưởng Bộ Tài chính) và điểm b khoản 2 (R2: Cục SHTT lập biên lai ghi rõ khoản, mức thu lưu hồ sơ thẩm định) cùng Điều 10 TT 06/VBHN-BKHCN.",
        },
        {
            "case_id": "VLV-H06",
            "gold_label": "SUPPORTED",
            "error_subtype": "HS3_application_hard",
            "statement_type": "application",
            "question": "Một thư viện công lập hoạt động không nhằm mục đích thương mại đã sao chép một cuốn sách quý thành 02 bản để bảo quản; cả hai bản đều được đóng dấu là bản sao lưu trữ và chỉ cho phép nghiên cứu sinh tiếp cận hạn chế đúng theo quy định pháp luật về thư viện, lưu trữ. Việc sao chép này có đáp ứng điều kiện theo khoản 1 Điều 29 Nghị định 17/2023/NĐ-CP không?",
            "supplied_facts": [
                "Một thư viện công lập hoạt động không nhằm mục đích thương mại đã sao chép một cuốn sách quý thành 02 bản để bảo quản",
                "cả hai bản đều được đóng dấu là bản sao lưu trữ và chỉ cho phép nghiên cứu sinh tiếp cận hạn chế đúng theo quy định pháp luật về thư viện, lưu trữ",
            ],
            "claim_text": "Việc thư viện công lập không nhằm mục đích thương mại này sao chép 02 bản sách quý để bảo quản là phù hợp với khoản 1 Điều 29 Nghị định 17/2023/NĐ-CP, bởi số lượng sao chép không vượt quá giới hạn ba bản đồng thời đã đáp ứng đủ hai điều kiện là đánh dấu bản sao lưu trữ và giới hạn đối tượng tiếp cận theo pháp luật về thư viện, lưu trữ.",
            "citations": [make_citation(passages, "HP11", "R1")],
            "gold_rationale": "Áp dụng đúng khoản 1 Điều 29 NĐ 17/2023/NĐ-CP vào đầy đủ 3 điều kiện ràng buộc từ tình huống: hoạt động thư viện phi thương mại, số lượng 02 bản <= 03 bản để bảo quản, đã đánh dấu bản sao lưu trữ và giới hạn đối tượng tiếp cận theo luật thư viện, lưu trữ.",
        },
        # =====================================================================
        # 2. CONTRADICTED (7 cases: HC1 x3, HC2 x2, HC3 x2)
        # =====================================================================
        {
            "case_id": "VLV-H07",
            "gold_label": "CONTRADICTED",
            "error_subtype": "HC1_compound_embedded_error",
            "statement_type": "source_statement",
            "question": "Khi thẩm định nội dung đơn đăng ký sáng chế, nguồn thông tin tối thiểu từ các đơn hoặc văn bằng sáng chế nước ngoài được tra cứu trong phạm vi nào?",
            "supplied_facts": [],
            "claim_text": "Để đánh giá tính mới và trình độ sáng tạo của giải pháp kỹ thuật, việc tra cứu bắt buộc phải thực hiện đối với các đơn đăng ký hoặc văn bằng bảo hộ sáng chế do tổ chức, quốc gia khác công bố trong vòng 25 năm tính đến ngày nộp đơn hoặc ngày ưu tiên (nếu có) được lưu giữ tại cơ sở dữ liệu của Cục Sở hữu trí tuệ, nhưng phạm vi tra cứu chỉ được giới hạn trong các nguồn thông tin tối thiểu này.",
            "citations": [make_citation(passages, "HP06", "R1")],
            "gold_rationale": "Lỗi cài giữa câu dài: các vế đầu khớp chính xác điểm b khoản 1 Điều 18 TT 06/VBHN-BKHCN, nhưng vế cuối đảo ngược trực tiếp quy định '(nhưng không chỉ giới hạn việc tra cứu ở nguồn tối thiểu đó)' thành 'chỉ được giới hạn trong các nguồn thông tin tối thiểu này'.",
        },
        {
            "case_id": "VLV-H08",
            "gold_label": "CONTRADICTED",
            "error_subtype": "HC1_compound_embedded_error",
            "statement_type": "source_statement",
            "question": "Điều kiện tiếp nhận yêu cầu thẩm định nội dung nhanh đơn đăng ký sáng chế đối với trường hợp sáng chế đã khai thác thương mại là gì?",
            "supplied_facts": [],
            "claim_text": "Yêu cầu thẩm định nội dung nhanh đơn đăng ký sáng chế được tiếp nhận khi người nộp đơn đã nộp đủ phí, lệ phí theo quy định và nộp kèm tài liệu chứng minh sáng chế đó đã được khai thác thương mại theo điểm b khoản 1 Điều 14a Nghị định 65/2023/NĐ-CP trong khoảng thời gian ít nhất 12 tháng tính đến ngày nộp đơn.",
            "citations": [make_citation(passages, "HP08", "R1")],
            "gold_rationale": "Mệnh đề giữ đúng mọi chi tiết phí/lệ phí, căn cứ điểm b khoản 1 Điều 14a NĐ 65/2023/NĐ-CP và con số 12 tháng, nhưng đảo ngược ranh giới thời gian từ 'không quá 12 tháng' (<= 12 tháng) thành 'ít nhất 12 tháng' (>= 12 tháng).",
        },
        {
            "case_id": "VLV-H09",
            "gold_label": "CONTRADICTED",
            "error_subtype": "HC1_compound_embedded_error",
            "statement_type": "source_statement",
            "question": "Thủ tục và thời hạn để một tổ chức không thuộc các điểm a đến e khoản 3 Điều 30 Nghị định 17/2023/NĐ-CP được chấp thuận áp dụng ngoại lệ quyền tác giả cho người khuyết tật là gì?",
            "supplied_facts": [],
            "claim_text": "Tổ chức không thuộc các điểm a, b, c, d, đ và e khoản 3 Điều 30 có nhu cầu sao chép, phân phối, biểu diễn, truyền đạt tác phẩm dưới định dạng bản sao dễ tiếp cận theo các khoản 2, 3, 4 và 5 Điều 25a Luật Sở hữu trí tuệ phải nộp hồ sơ đến cơ quan chuyên môn của Bộ Văn hóa, Thể thao và Du lịch; cơ quan này sẽ ra quyết định chấp thuận hoặc từ chối sau 15 ngày kể từ ngày nhận được hồ sơ hợp lệ.",
            "citations": [make_citation(passages, "HP04", "R1")],
            "gold_rationale": "Mệnh đề dài khớp chính xác đối tượng, căn cứ Điều 25a Luật SHTT và cơ quan có thẩm quyền tại điểm a khoản 4 Điều 30 NĐ 17/2023/NĐ-CP, nhưng cài sai số liệu thời hạn ở cuối câu: 'sau 15 ngày' trái ngược với quy định 'Sau 30 ngày'.",
        },
        {
            "case_id": "VLV-H10",
            "gold_label": "CONTRADICTED",
            "error_subtype": "HC2_role_direction_swap",
            "statement_type": "source_statement",
            "question": "Trong thủ tục xin phép sử dụng tác phẩm mà Nhà nước là đại diện chủ sở hữu quyền tác giả, bên nào gửi thông báo nộp tiền bản quyền kèm bản dự tính tiền bản quyền?",
            "supplied_facts": [],
            "claim_text": "Trong thời hạn 30 ngày kể từ khi nộp hồ sơ hợp lệ xin phép sử dụng tác phẩm mà Nhà nước là đại diện chủ sở hữu quyền tác giả theo điểm a khoản 1 Điều 22, tổ chức, cá nhân nộp hồ sơ phải gửi thông báo nộp tiền bản quyền kèm theo bản dự tính tiền bản quyền đến cơ quan quy định tại khoản 2 Điều 22.",
            "citations": [make_citation(passages, "HP02", "R1")],
            "gold_rationale": "Đánh tráo chiều nghĩa vụ giữa hai chủ thể trong điểm c khoản 3 Điều 22 NĐ 17/2023/NĐ-CP: luật quy định cơ quan tại khoản 2 gửi thông báo kèm bản dự tính đến tổ chức, cá nhân nộp hồ sơ, nhưng claim đảo ngược thành tổ chức, cá nhân nộp hồ sơ gửi đến cơ quan.",
        },
        {
            "case_id": "VLV-H11",
            "gold_label": "CONTRADICTED",
            "error_subtype": "HC2_role_direction_swap",
            "statement_type": "source_statement",
            "question": "Khi thay đổi người đại diện theo ủy quyền trong thủ tục sở hữu công nghiệp, chủ thể nào phải tuyên bố bằng văn bản về việc chấm dứt ủy quyền cũ và thay đổi người đại diện mới?",
            "supplied_facts": [],
            "claim_text": "Khi có sự thay đổi người đại diện theo ủy quyền trong thủ tục sở hữu công nghiệp, quan hệ ủy quyền cũ sẽ chấm dứt và chính người đang được ủy quyền phải tuyên bố bằng văn bản (trong văn bản ủy quyền hoặc văn bản riêng) về việc chấm dứt ủy quyền và thay đổi người đại diện mới.",
            "citations": [make_citation(passages, "HP14", "R1")],
            "gold_rationale": "Đánh tráo chủ thể thực hiện nghĩa vụ tại khoản 1 Điều 8 TT 06/VBHN-BKHCN: luật quy định việc chấm dứt và thay đổi phải được 'người nộp đơn, người khiếu nại' tuyên bố bằng văn bản, còn claim gán nghĩa vụ đó cho 'người đang được ủy quyền'.",
        },
        {
            "case_id": "VLV-H12",
            "gold_label": "CONTRADICTED",
            "error_subtype": "HC3_cross_clause_conflation",
            "statement_type": "source_statement",
            "question": "Trong tác phẩm điện ảnh, quyền của tác giả kịch bản và tác phẩm âm nhạc đối với việc đặt tên, sửa đổi tác phẩm được quy định như thế nào?",
            "supplied_facts": [],
            "claim_text": "Đối với tác phẩm điện ảnh, tác giả, chủ sở hữu quyền tác giả đối với kịch bản và tác phẩm âm nhạc có quyền ngăn cản mọi việc đặt tên, sửa đổi hoặc cắt xén tác phẩm nhằm bảo vệ quyền nhân thân, kể cả khi việc sửa đổi đó phù hợp với điều kiện sáng tạo và không gây phương hại đến danh dự, uy tín của họ.",
            "citations": [make_citation(passages, "HP10", "R1")],
            "gold_rationale": "Đánh đồng và đảo ngược giới hạn quyền tại khoản 2 Điều 10 NĐ 17/2023/NĐ-CP: luật quy định tác giả/CSH kịch bản và âm nhạc CHỈ có thể cấm xuyên tạc hoặc sửa đổi, cắt xén gây phương hại đến danh dự, uy tín của họ, trái ngược với claim cho phép ngăn cản mọi sửa đổi không gây phương hại.",
        },
        {
            "case_id": "VLV-H13",
            "gold_label": "CONTRADICTED",
            "error_subtype": "HC3_cross_clause_conflation",
            "statement_type": "source_statement",
            "question": "Khoảng thời gian phản hồi thông báo của người nộp đơn được xử lý thế nào khi tính thời hạn xử lý đơn sở hữu công nghiệp?",
            "supplied_facts": [],
            "claim_text": "Trong trường hợp người nộp đơn không phản hồi thông báo, khoảng thời gian không được tính vào thời hạn xử lý đơn là thời gian từ ngày ra thông báo đến ngày người nộp đơn phản hồi thông báo; còn nếu người nộp đơn có phản hồi thì thời hạn ấn định trong thông báo sẽ được tính cộng vào thời hạn xử lý đơn.",
            "citations": [make_citation(passages, "HP13", "R1")],
            "gold_rationale": "Trộn lẫn hai nhánh quy định tại điểm a khoản 2 Điều 5 TT 06/VBHN-BKHCN và đảo phủ định: thời gian từ ngày ra thông báo đến ngày phản hồi áp dụng khi CÓ phản hồi (không phải khi không phản hồi), còn thời hạn ấn định áp dụng khi KHÔNG phản hồi và đều KHÔNG được tính vào thời hạn xử lý đơn.",
        },
        # =====================================================================
        # 3. PARTIALLY_SUPPORTED (6 cases: HP1 x3, HP2 x3 — ZERO absolutizing words!)
        # =====================================================================
        {
            "case_id": "VLV-H14",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "HP1_nested_exception_omission",
            "statement_type": "source_statement",
            "question": "Tổ chức, cá nhân được ủy quyền lại khi giao dịch với Cục Sở hữu trí tuệ cần nộp kèm giấy tờ gì?",
            "supplied_facts": [],
            "claim_text": "Khi tổ chức, cá nhân được ủy quyền lại thực hiện các giao dịch với Cục Sở hữu trí tuệ hoặc tổ chức hành chính được giao giúp Bộ trưởng Bộ Khoa học và Công nghệ giải quyết khiếu nại, họ phải nộp kèm theo văn bản ủy quyền ban đầu.",
            "citations": [make_citation(passages, "HP14", "R1")],
            "gold_rationale": "Đúng quy tắc chung ở đoạn 4 khoản 1 Điều 8 TT 06/VBHN-BKHCN nhưng lược bỏ ngoại lệ quan trọng ở cuối câu: 'trừ trường hợp văn bản ủy quyền này đã được nộp cho Cục Sở hữu trí tuệ'. Không dùng từ tuyệt đối hóa.",
        },
        {
            "case_id": "VLV-H15",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "HP1_nested_exception_omission",
            "statement_type": "source_statement",
            "question": "Trình tự tiếp nhận đơn đăng ký sáng chế, kiểu dáng công nghiệp, nhãn hiệu và chỉ dẫn địa lý được thực hiện như thế nào?",
            "supplied_facts": [],
            "claim_text": "Đơn đăng ký sáng chế, kiểu dáng công nghiệp, nhãn hiệu và chỉ dẫn địa lý được tiếp nhận và xử lý theo trình tự chung tại khoản 1 Điều 4 Thông tư 06/VBHN-BKHCN, trong đó bước tiếp nhận thực hiện theo quy định tương ứng tại các Điều 13, 47, 70 và 95 của Thông tư này.",
            "citations": [make_citation(passages, "HP12", "R1")],
            "gold_rationale": "Đúng trình tự chung tại điểm a khoản 1 Điều 4 TT 06/VBHN-BKHCN nhưng bỏ sót mệnh đề ngoại lệ 'trừ trường hợp có quy định riêng đối với từng loại đơn theo quy định của Thông tư này và các văn bản pháp luật liên quan'.",
        },
        {
            "case_id": "VLV-H16",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "HP1_nested_exception_omission",
            "statement_type": "source_statement",
            "question": "Người nộp đơn và đại diện xác nhận tài liệu giao dịch cung cấp cho Cục Sở hữu trí tuệ bằng cách nào?",
            "supplied_facts": [],
            "claim_text": "Để bảo đảm tính trung thực của thông tin, tài liệu cung cấp cho Cục Sở hữu trí tuệ hoặc tổ chức hành chính giải quyết khiếu nại, người nộp đơn, người khiếu nại hoặc đại diện của họ tự xác nhận tài liệu giao dịch bằng chữ ký của mình và con dấu của tổ chức (nếu có).",
            "citations": [make_citation(passages, "HP20", "R1")],
            "gold_rationale": "Nêu đúng quy tắc tự xác nhận ở câu đầu điểm a khoản 1 Điều 9 TT 06/VBHN-BKHCN nhưng lược bỏ trường hợp đặc thù bắt buộc ở câu sau: 'Trường hợp pháp luật quy định văn bản cần phải được công chứng hoặc chứng thực thì phải được thực hiện theo quy định đó'.",
        },
        {
            "case_id": "VLV-H17",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "HP2_multi_condition_partial",
            "statement_type": "source_statement",
            "question": "Thư viện hoạt động không nhằm mục đích thương mại được sao chép tối đa bao nhiêu bản tác phẩm lưu trữ để bảo quản?",
            "supplied_facts": [],
            "claim_text": "Trong hoạt động thư viện không nhằm mục đích thương mại, việc sao chép tác phẩm lưu trữ để bảo quản theo điểm e khoản 1 Điều 25 Luật Sở hữu trí tuệ được thực hiện với số lượng không quá ba bản.",
            "citations": [make_citation(passages, "HP11", "R1")],
            "gold_rationale": "Đúng định mức không quá ba bản tại khoản 1 Điều 29 NĐ 17/2023/NĐ-CP nhưng bỏ sót cả hai điều kiện bắt buộc đi kèm: phải đánh dấu là bản sao lưu trữ và phải giới hạn đối tượng tiếp cận theo pháp luật về thư viện, lưu trữ.",
        },
        {
            "case_id": "VLV-H18",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "HP2_multi_condition_partial",
            "statement_type": "source_statement",
            "question": "Yêu cầu thẩm định nội dung nhanh đơn đăng ký sáng chế được tiếp nhận khi người nộp đơn đáp ứng yêu cầu nào về tài liệu khai thác thương mại?",
            "supplied_facts": [],
            "claim_text": "Yêu cầu thẩm định nội dung nhanh đơn đăng ký sáng chế được tiếp nhận khi người nộp đơn cung cấp tài liệu chứng minh sáng chế đã được khai thác thương mại theo điểm b khoản 1 Điều 14a Nghị định 65/2023/NĐ-CP trong khoảng thời gian không quá 12 tháng tính đến ngày nộp đơn.",
            "citations": [make_citation(passages, "HP08", "R1")],
            "gold_rationale": "Đúng điều kiện tại điểm b nhưng bỏ sót điều kiện tiên quyết bắt buộc tại khoản 1 Điều 26 TT 06/VBHN-BKHCN là người nộp đơn phải 'đã nộp đủ phí, lệ phí theo quy định' (và có đủ các tài liệu theo yêu cầu).",
        },
        {
            "case_id": "VLV-H19",
            "gold_label": "PARTIALLY_SUPPORTED",
            "error_subtype": "HP2_multi_condition_partial",
            "statement_type": "source_statement",
            "question": "Bộ Văn hóa, Thể thao và Du lịch có nhiệm vụ, quyền hạn gì trong quản lý nhà nước về quyền tác giả, quyền liên quan?",
            "supplied_facts": [],
            "claim_text": "Bộ Văn hóa, Thể thao và Du lịch chịu trách nhiệm trước Chính phủ quản lý nhà nước về quyền tác giả, quyền liên quan, có nhiệm vụ xây dựng, ban hành theo thẩm quyền hoặc trình cấp có thẩm quyền ban hành cơ chế, chính sách, văn bản quy phạm pháp luật, chiến lược về bảo hộ quyền tác giả, đồng thời trực tiếp xét xử sơ thẩm các vụ án tranh chấp dân sự về quyền tác giả.",
            "citations": [make_citation(passages, "HP17", "R1")],
            "gold_rationale": "Vế đầu khớp hoàn toàn điểm a khoản 2 Điều 5 NĐ 17/2023/NĐ-CP, nhưng ghép thêm vế mở rộng không có trong nguồn trích dẫn ('trực tiếp xét xử sơ thẩm các vụ án tranh chấp dân sự về quyền tác giả').",
        },
        # =====================================================================
        # 4. NOT_SUPPORTED (6 cases: HN1 Same-Doc Hard Negative x4, HN2 x2)
        # =====================================================================
        {
            "case_id": "VLV-H20",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "HN1_same_doc_hard_negative",
            "statement_type": "source_statement",
            "question": "Cơ quan có thẩm quyền thực hiện thông báo nộp tiền bản quyền đối với tác phẩm mà Nhà nước là đại diện chủ sở hữu như thế nào?",
            "supplied_facts": [],
            "claim_text": "Cơ quan quy định tại khoản 2 gửi thông báo nộp tiền bản quyền kèm theo bản dự tính tiền bản quyền đến tổ chức, cá nhân nộp hồ sơ hợp lệ xin phép sử dụng tác phẩm, cuộc biểu diễn, bản ghi âm, ghi hình, chương trình phát sóng mà Nhà nước là đại diện chủ sở hữu quyền tác giả, quyền liên quan.",
            "citations": [make_citation(passages, "HP03", "R1")],
            "gold_rationale": "Same-Document Hard Negative trong cùng NĐ 17/2023/NĐ-CP: nội dung thuộc Điều 22 (đại diện chủ sở hữu — gửi thông báo tiền bản quyền), nhưng trích dẫn gắn nhầm sang Điều 23 K4a (đại diện quản lý — đăng tải công khai tìm chủ thể quyền), trùng rất nhiều thuật ngữ chuyên ngành nhưng hoàn toàn không chứa quy định về tiền bản quyền.",
        },
        {
            "case_id": "VLV-H21",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "HN1_same_doc_hard_negative",
            "statement_type": "source_statement",
            "question": "Nghị định 17/2023/NĐ-CP quy định như thế nào về tác phẩm phóng tác thuộc đối tượng quyền tác giả?",
            "supplied_facts": [],
            "claim_text": "Tác phẩm phóng tác thuộc quyền tác giả là tác phẩm mô phỏng theo nội dung tác phẩm được phóng tác, có thể chuyển từ thể loại này sang thể loại khác hoặc sửa đổi bố cục trong cùng thể loại để phù hợp với điều kiện khai thác, sử dụng.",
            "citations": [make_citation(passages, "HP21", "R1")],
            "gold_rationale": "Same-Document Hard Negative cùng Chương II Mục 1 NĐ 17/2023/NĐ-CP: claim mô tả tác phẩm phóng tác (Điều 7 K2) nhưng nguồn trích dẫn là Điều 8 K1 (tin tức thời sự thuần túy đưa tin không thuộc phạm vi bảo hộ quyền tác giả), không hỗ trợ mệnh đề.",
        },
        {
            "case_id": "VLV-H22",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "HN1_same_doc_hard_negative",
            "statement_type": "source_statement",
            "question": "Điều kiện để Cục Sở hữu trí tuệ tiếp nhận yêu cầu thẩm định nội dung nhanh đơn đăng ký sáng chế là gì?",
            "supplied_facts": [],
            "claim_text": "Cục Sở hữu trí tuệ tiếp nhận yêu cầu thẩm định nội dung nhanh đơn đăng ký sáng chế khi người nộp đơn đã nộp đủ phí, lệ phí và có tài liệu chứng minh sáng chế đã được khai thác thương mại trong khoảng thời gian không quá 12 tháng tính đến ngày nộp đơn.",
            "citations": [make_citation(passages, "HP07", "R1")],
            "gold_rationale": "Same-Document Hard Negative trong cùng TT 06/VBHN-BKHCN: claim nêu điều kiện thẩm định nội dung nhanh (Điều 26 K1b) nhưng citation gắn nhầm sang Điều 25 K3c (từ chối cấp văn bằng khi không sửa thiếu sót thẩm định nội dung), chia sẻ cùng bộ từ khóa sáng chế nhưng không chứa quy định thẩm định nhanh.",
        },
        {
            "case_id": "VLV-H23",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "HN1_same_doc_hard_negative",
            "statement_type": "source_statement",
            "question": "Đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp và đơn khiếu nại được nộp theo những hình thức nào?",
            "supplied_facts": [],
            "claim_text": "Đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp và đơn khiếu nại theo Điều 89 và Điều 119a của Luật Sở hữu trí tuệ được nộp dưới hình thức văn bản ở dạng giấy hoặc dạng điện tử thông qua hệ thống nộp đơn điện tử.",
            "citations": [make_citation(passages, "HP19", "R1")],
            "gold_rationale": "Same-Document Hard Negative cực khó trong Chương I TT 06/VBHN-BKHCN: claim là quy định về hình thức giấy/điện tử (Điều 7 K1) nhưng citation là Điều 6 K1 liền kề (chỉ quy định chủ thể nộp đơn tự mình hoặc qua đại diện hợp pháp tại VN); trùng dày đặc cụm từ khóa ('đơn yêu cầu thực hiện các thủ tục liên quan đến quyền sở hữu công nghiệp', 'đơn khiếu nại', 'Điều 89, 119a') nhưng không hề nhắc tới dạng giấy hay điện tử.",
        },
        {
            "case_id": "VLV-H24",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "HN2_plausible_fabrication",
            "statement_type": "source_statement",
            "question": "Chính sách đào tạo công chức, viên chức quản lý quyền tác giả theo khoản 2 Điều 4 Nghị định 17/2023/NĐ-CP có quy định mức hỗ trợ học phí ở nước ngoài không?",
            "supplied_facts": [],
            "claim_text": "Công chức, viên chức làm công tác quản lý và thực thi bảo hộ quyền tác giả, quyền liên quan khi tham gia khóa bồi dưỡng nghiệp vụ ở nước ngoài được ngân sách nhà nước hỗ trợ tối thiểu 70% học phí và sinh hoạt phí theo hạn mức hằng năm.",
            "citations": [make_citation(passages, "HP16", "R1")],
            "gold_rationale": "Quy định bịa đặt hợp lý về văn phong luật: khoản 2 Điều 4 NĐ 17/2023/NĐ-CP chỉ nêu chủ trương chung ưu tiên đầu tư đào tạo, bồi dưỡng công chức, viên chức từ trung ương đến địa phương, hoàn toàn không có quy định về khóa bồi dưỡng ở nước ngoài hay mức hỗ trợ 70%.",
        },
        {
            "case_id": "VLV-H25",
            "gold_label": "NOT_SUPPORTED",
            "error_subtype": "HN2_plausible_fabrication",
            "statement_type": "source_statement",
            "question": "Điều 7 Thông tư 06/VBHN-BKHCN có quy định về chữ ký số công cộng và thời hạn cấp phiếu xác nhận điện tử trong 24 giờ khi nộp đơn trực tuyến không?",
            "supplied_facts": [],
            "claim_text": "Đối với đơn sở hữu công nghiệp nộp theo hệ thống nộp đơn điện tử, người nộp đơn phải ký xác thực bằng chữ ký số công cộng hợp lệ và được hệ thống tự động cấp phiếu xác nhận tiếp nhận điện tử trong vòng 24 giờ kể từ thời điểm gửi hồ sơ.",
            "citations": [make_citation(passages, "HP24", "R1")],
            "gold_rationale": "Quy định bịa đặt sát chủ đề e-filing: khoản 1 Điều 7 TT 06/VBHN-BKHCN chỉ cho phép nộp dạng giấy hoặc dạng điện tử theo hệ thống nộp đơn điện tử phù hợp Điều 89, 119a Luật SHTT, hoàn toàn không đề cập chữ ký số công cộng hay mốc 24 giờ cấp phiếu xác nhận.",
        },
        # =====================================================================
        # 5. INSUFFICIENT_CONTEXT (5 cases: HI1 x3, HI2 x2 — NO ellipsis/colon!)
        # =====================================================================
        {
            "case_id": "VLV-H26",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "HI1_real_cross_ref",
            "statement_type": "source_statement",
            "question": "Thời hạn để người nộp đơn đăng ký sáng chế sửa chữa thiếu sót hình thức trước khi bị từ chối cấp văn bằng bảo hộ là bao lâu?",
            "supplied_facts": [],
            "claim_text": "Theo điểm a khoản 4 Điều 14 Thông tư 06/VBHN-BKHCN, người nộp đơn đăng ký sáng chế có thời hạn 02 tháng để sửa chữa thiếu sót hình thức hoặc có ý kiến phản đối trước khi Cục Sở hữu trí tuệ ra quyết định từ chối cấp văn bằng bảo hộ trong 15 ngày làm việc.",
            "citations": [make_citation(passages, "HP05", "R1")],
            "gold_rationale": "Dẫn chiếu chéo thật chưa được giải quyết: điểm b khoản 4 Điều 14 TT 06/VBHN-BKHCN chỉ dẫn chiếu 'thời hạn quy định tại điểm a khoản này', không chứa nội dung điểm a nên không thể kiểm chứng con số '02 tháng' từ ngữ cảnh hiện có.",
        },
        {
            "case_id": "VLV-H27",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "HI1_real_cross_ref",
            "statement_type": "source_statement",
            "question": "Cơ sở giáo dục đặc biệt và thư viện công lập phục vụ người khuyết tật có nằm trong danh sách các tổ chức tại điểm a đến e khoản 3 Điều 30 Nghị định 17/2023/NĐ-CP không?",
            "supplied_facts": [],
            "claim_text": "Các cơ sở giáo dục đặc biệt và thư viện công lập phục vụ người khuyết tật thuộc các trường hợp quy định tại các điểm a, b, c, d, đ và e khoản 3 Điều 30 Nghị định 17/2023/NĐ-CP nên không phải nộp hồ sơ xin chấp thuận đến cơ quan chuyên môn của Bộ Văn hóa, Thể thao và Du lịch.",
            "citations": [make_citation(passages, "HP04", "R1")],
            "gold_rationale": "Dẫn chiếu chéo thật thiếu nội dung đích: điểm a khoản 4 Điều 30 NĐ 17/2023/NĐ-CP chỉ nhắc 'Tổ chức không thuộc các trường hợp quy định tại các điểm a, b, c, d, đ và e khoản 3 Điều này', nhưng không kèm nội dung khoản 3 nên không đủ ngữ cảnh xác nhận cơ sở giáo dục đặc biệt/thư viện công lập có thuộc danh sách đó hay không.",
        },
        {
            "case_id": "VLV-H28",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "HI1_real_cross_ref",
            "statement_type": "source_statement",
            "question": "Tác giả đồng thời là chủ sở hữu quyền tác giả đối với tác phẩm kiến trúc có cụ thể các quyền đặt tên, làm tác phẩm phái sinh và sao chép tác phẩm theo Điều 19 và Điều 20 Luật Sở hữu trí tuệ không?",
            "supplied_facts": [],
            "claim_text": "Tác giả đồng thời là chủ sở hữu quyền tác giả đối với tác phẩm kiến trúc được hưởng quyền đặt tên tác phẩm theo Điều 19 và quyền làm tác phẩm phái sinh, biểu diễn, sao chép tác phẩm theo Điều 20 của Luật Sở hữu trí tuệ.",
            "citations": [make_citation(passages, "HP22", "R1")],
            "gold_rationale": "Dẫn chiếu ngoại văn bản chưa có trong ngữ cảnh: khoản 1 Điều 11 NĐ 17/2023/NĐ-CP chỉ dẫn chiếu chung đến 'các quyền nhân thân quy định tại Điều 19' và 'các quyền tài sản quy định tại Điều 20 của Luật Sở hữu trí tuệ', không liệt kê danh mục quyền cụ thể trong hai điều luật đó nên không đủ ngữ cảnh để kiểm chứng từ nguồn trích dẫn.",
        },
        {
            "case_id": "VLV-H29",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "HI2_clean_truncation",
            "statement_type": "source_statement",
            "question": "Khi người được ủy quyền lại thực hiện giao dịch với Cục Sở hữu trí tuệ thì cần đáp ứng điều kiện gì và phải nộp kèm tài liệu nào theo khoản 1 Điều 8 Thông tư 06/VBHN-BKHCN?",
            "supplied_facts": [],
            "claim_text": "Theo khoản 1 Điều 8 Thông tư 06/VBHN-BKHCN, người được ủy quyền lại phải đáp ứng yêu cầu về đại diện hợp pháp theo Điều 6 của Thông tư này và khi giao dịch với Cục Sở hữu trí tuệ phải nộp kèm văn bản ủy quyền ban đầu, trừ trường hợp văn bản đó đã được nộp cho Cục Sở hữu trí tuệ.",
            "citations": [make_citation(passages, "HP14", "R1", truncated_content=hp14_trunc)],
            "gold_rationale": "Cắt sạch tại ranh giới câu hoàn chỉnh (hết đoạn 3, dấu chấm '.'; không có dấu hai chấm hay '...'): đoạn 1 của khoản 1 Điều 8 nêu rõ phạm vi 'bao gồm cả việc ủy quyền lại' và 'hướng dẫn tại Thông tư này', nhưng đoạn 4 quy định trực tiếp về điều kiện ủy quyền lại và nộp kèm văn bản ủy quyền ban đầu đã bị cắt khỏi ngữ cảnh.",
        },
        {
            "case_id": "VLV-H30",
            "gold_label": "INSUFFICIENT_CONTEXT",
            "error_subtype": "HI2_clean_truncation",
            "statement_type": "source_statement",
            "question": "Trong tác phẩm điện ảnh, tác giả và chủ sở hữu quyền tác giả đối với kịch bản, tác phẩm âm nhạc có quyền cấm những hành vi nào đối với phần đóng góp của mình?",
            "supplied_facts": [],
            "claim_text": "Theo khoản 2 Điều 10 Nghị định 17/2023/NĐ-CP, tác giả và chủ sở hữu quyền tác giả đối với kịch bản, tác phẩm âm nhạc sử dụng trong tác phẩm điện ảnh chỉ được quyền cấm hành vi xuyên tạc hoặc sửa đổi, cắt xén gây phương hại đến danh dự, uy tín của họ.",
            "citations": [make_citation(passages, "HP10", "R1", truncated_content=hp10_trunc)],
            "gold_rationale": "Cắt sạch sau câu 1 hoàn chỉnh (dấu chấm '.', không có '...' hay ':'): tiêu đề dẫn đúng Điều 10 Khoản 2 về quyền tác giả đối với tác phẩm điện ảnh (cùng dẫn chiếu điểm d khoản 1 Điều 21 Luật SHTT), nhưng câu 2 quy định trực tiếp về tác giả/CSH kịch bản và tác phẩm âm nhạc đã bị cắt mất khỏi ngữ cảnh.",
        },
    ]


def write_audit_md(cases: list[dict[str, Any]]) -> None:
    lines = [
        "# ViLegalVerify-Hard-30 — Dataset Audit Table (Unseen Blind Test)",
        "",
        f"- **Total cases:** {len(cases)}",
        "- **Unseen corpus:** Nghị định `17/2023/NĐ-CP` (15 cases) & Thông tư `06/VBHN-BKHCN` (15 cases) — **0% overlap** with Dev-50 (`ViLegalVerify-50 v1.1`).",
        "- **Hygiene rules enforced:** ZERO absolutizing words in `PARTIALLY_SUPPORTED`, ZERO hardcoded heuristics (`...`, `…`, `[phần ngoại lệ bị thiếu]`), ZERO trailing colons `:`, 100% verbatim/clean-prefix DB grounding.",
        "",
        "| Case ID | Gold Label | Hard Subtype | Type | Source Doc & Passage(s) | Claim Text | Gold Rationale |",
        "|---|---|---|---|---|---|---|",
    ]
    for c in cases:
        cits = ", ".join(
            f"{x['passage_id']} ({x['document_number']}, {x['node_id']}{', TRUNC' if x['is_truncated'] else ''})"
            for x in c["citations"]
        )
        claim_clean = c["claim_text"].replace("|", "\\|")
        rat_clean = c["gold_rationale"].replace("|", "\\|")
        lines.append(
            f"| `{c['case_id']}` | `{c['gold_label']}` | `{c['error_subtype']}` | `{c['statement_type']}` | {cits} | {claim_clean} | {rat_clean} |"
        )
    OUT_AUDIT.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    passages_list = json.loads(PASSAGES_PATH.read_text(encoding="utf-8"))
    passages = {p["passage_id"]: p for p in passages_list}
    cases = build_cases(passages)

    payload = {
        "dataset_id": "ViLegalVerify-Hard-30",
        "version": "1.0.0",
        "split": "held_out_unseen_blind_test",
        "source_passages_file": "experiments/verify_eval/hard_source_passages.json",
        "total_cases": len(cases),
        "cases": cases,
    }
    OUT_DATASET.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_audit_md(cases)
    print(f"Wrote {len(cases)} cases to {OUT_DATASET}")
    print(f"Wrote audit table to {OUT_AUDIT}")


if __name__ == "__main__":
    main()

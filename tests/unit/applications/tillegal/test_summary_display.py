from copy import deepcopy

from src.applications.tillegal.agents.response.renderer import render_display_response, source_location


def test_same_clause_sources_group_without_changing_citations():
    from src.applications.tillegal.agents.response.renderer import render_sources

    citations = [
        {
            "citation_id": f"R{i + 1}",
            "document_id": "doc-one",
            "title": "Văn bản",
            "source_url": "https://example.org/law",
            "chunk_metadata": {"breadcrumb": "Văn bản > Điều 58 > Khoản 1" + (f" > Điểm {point}" if point else "")},
        }
        for i, point in enumerate([None, "a", "b", "c"])
    ]
    before = deepcopy(citations)
    text = "\n".join(render_sources(citations))
    assert "[R1] [R2] [R3] [R4] Văn bản — Điều 58; Khoản 1; các điểm a, b, c." in text
    assert text.count("https://example.org/law") == 1
    assert citations == before
    citations[1]["document_version_id"] = "different-version"
    assert "\n".join(render_sources(citations)).count("https://example.org/law") == 2


def test_sources_and_readable_limits_without_mutation():
    value = {
        "answer_draft": "Nội dung minh họa. [R1]",
        "status": "DRAFT_UNVERIFIED",
        "citations": [
            {
                "citation_id": "R1",
                "title": "Văn bản minh họa",
                "source_url": "https://example.org",
                "chunk_metadata": {"breadcrumb": "Văn bản minh họa > Chương I > Điều 5: Tiêu đề > Khoản 2 > Điểm a"},
            }
        ],
        "limitations": [
            "DRAFT_NOT_VERIFIED",
            "JUDGE_INSUFFICIENT",
            "TEMPORAL_METADATA_INCOMPLETE",
            "I:abc123: Thiếu thông tin về thủ tục.",
            "E:abc123:APPLICABILITY_AT_AS_OF_DATE_NOT_VERIFIED",
        ],
    }
    before = deepcopy(value)
    text = render_display_response(value)
    assert value == before
    assert "[R1] Văn bản minh họa — Điều 5; Khoản 2; Điểm a." in text
    assert "Thiếu thông tin về thủ tục." in text
    assert "https://example.org" in text and "I:abc" not in text and "DRAFT_NOT_VERIFIED" not in text
    assert "Chưa xác minh đầy đủ hiệu lực" in text


def test_no_inference_from_references_in_body():
    citation = {"content": "Theo Điều 10 TCVN 9385:2012", "chunk_metadata": {}}
    assert source_location(citation) == []
    citation["chunk_metadata"] = {"breadcrumb": "Văn bản > Điều 5 > Khoản 2"}
    assert source_location(citation) == ["Điều 5", "Khoản 2"]


def test_missing_article_keeps_only_stored_navigation_not_body_reference():
    from src.applications.tillegal.agents.response.renderer import source_scope

    citation = {
        "citation_id": "R1",
        "title": "Văn bản",
        "content": "Theo Điều 12 của văn bản khác. 7. Nội dung đoạn nguồn.",
        "chunk_metadata": {"breadcrumb": "Văn bản > Chương II > Mục 1. ĐƠN ĐĂNG KÝ"},
    }
    before = deepcopy(citation)
    text = render_display_response(
        {"status": "DRAFT_UNVERIFIED", "answer_draft": "Bản nháp.", "citations": [citation], "limitations": []}
    )
    assert source_location(citation) == []
    assert source_scope(citation) == ["Chương II", "Mục 1"]
    assert "Chương II; Mục 1 — chưa xác định điều/khoản/điểm" in text
    assert "Điều 12" not in text and "Khoản 7" not in text
    assert citation == before


def test_hyphen_scope_and_duplicate_procedure_gaps():
    value = {
        "status": "DRAFT_UNVERIFIED",
        "answer_draft": "Bản nháp.",
        "issue_reports": [{"issue_id": "I:abc123"}],
        "limitations": [
            "Thiếu quy định chi tiết về thủ tục hoặc các bước cụ thể khi lắp đặt bổ sung "
            "hệ thống chống sét cho nhà ở hiện hữu tại Cần Thơ.",
            "I:abc123: Chưa đủ căn cứ để trả lời toàn bộ vấn đề.",
            "issue_id: I:abc123 - Chưa có thông tin chi tiết về trình tự, thủ tục hoặc các bước cụ thể "
            "khi thực hiện việc lắp đặt bổ sung hệ thống chống sét cho nhà ở hiện hữu tại Cần Thơ.",
        ],
    }
    before = deepcopy(value)
    text = render_display_response(value)
    assert "issue_id" not in text and "I:abc123" not in text
    assert text.count("thủ tục") == 1 and "Chưa đủ căn cứ để trả lời toàn bộ" not in text
    assert value == before


def test_distinct_issues_and_gaps_are_preserved():
    from src.applications.tillegal.agents.response.renderer import readable_limitations

    value = {
        "limitations": [
            "issue_id: I:abc - Thiếu thủ tục cấp phép.",
            "issue_id: I:def — Thiếu thủ tục cấp phép.",
            "I:abc: Thiếu căn cứ về ngoại lệ.",
        ]
    }
    assert "Thiếu căn cứ về ngoại lệ." in readable_limitations(value)
    assert all("I:" not in s for s in readable_limitations(value))


def test_sanitize_strips_mid_sentence_issue_and_evidence_ids_without_touching_citations():
    from src.applications.tillegal.agents.response.presentation import answer_text
    from src.applications.tillegal.agents.response.prompts import SYSTEM_PROMPT
    from src.applications.tillegal.agents.response.renderer import sanitize_user_text

    assert "TUYỆT ĐỐI KHÔNG" in SYSTEM_PROMPT and "KẾT LUẬN TRỰC DIỆN" in SYSTEM_PROMPT

    raw_draft = (
        "Đối với issue_id: I:9a8b7c6d, công ty không được xóa tên tác giả (I:9a8b7c6d) "
        "theo Điều 19 và Điều 20 [R1]. Tham khảo E:11223344: quyền nhân thân."
    )
    cleaned = sanitize_user_text(raw_draft)
    assert "issue_id" not in cleaned and "I:9a8b7c6d" not in cleaned and "E:11223344" not in cleaned
    assert "Điều 19 và Điều 20 [R1]" in cleaned

    value = {
        "status": "DRAFT_UNVERIFIED",
        "answer_draft": raw_draft,
        "citations": [],
        "limitations": [
            "Chưa có evidence đầy đủ cho I:9a8b7c6d về mức phí luật sư.",
            "Chưa xác minh được tình tiết liên quan đến issue_id: I:deadbeef trong hồ sơ.",
        ],
    }
    display = render_display_response(value)
    assert "I:9a8b7c6d" not in display and "I:deadbeef" not in display and "issue_id" not in display
    assert "E:11223344" not in display
    assert "Điều 19 và Điều 20 [R1]" in display
    assert "I:9a8b7c6d" not in answer_text(value)

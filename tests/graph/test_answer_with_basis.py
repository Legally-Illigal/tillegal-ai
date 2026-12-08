"""Presentation and BE/FE compatibility; no live model or legal-quality evaluation."""

from copy import deepcopy
from types import SimpleNamespace

from src.applications.tillegal.agents.response.presentation import citation_basis
from src.applications.tillegal.graphs.display import render_workflow_display, verification_summary


def citation(index=1):
    return {
        "citation_id": f"R{index}",
        "title": "Văn bản mẫu",
        "document_id": "same-document",
        "content": "Nội dung nguồn mẫu; giữ nguyên dấu câu.",
        "source_url": "https://example.org/law",
        "chunk_metadata": {"breadcrumb": f"Văn bản mẫu > Điều 72 > Khoản {index} > Điểm a"},
    }


def test_each_citation_keeps_location_and_url_without_dumping_or_mutating_source():
    citations = [citation(), citation(2)]
    before = deepcopy(citations)
    text = "\n".join(citation_basis(citations))
    assert "[R1]" in text and "[R2]" in text
    assert "Điều 72; Khoản 1; Điểm a" in text
    assert "Điều 72; Khoản 2; Điểm a" in text
    assert citations[0]["content"] not in text
    assert "Trích đoạn nguồn" not in text
    assert text.count("URL: https://example.org/law") == 2
    assert citations == before


def test_unknown_source_fields_never_invent_locations_or_link():
    item = {
        "citation_id": "R1",
        "content": "Theo Điều 74 của văn bản khác. " + "X" * 900,
        "source_url": "javascript:alert(1)",
        "chunk_metadata": {},
    }
    before = deepcopy(item)
    text = "\n".join(citation_basis([item]))
    assert "chưa xác định điều/khoản/điểm" in text
    assert "URL nguồn chưa có" in text
    assert item["content"] not in text
    assert "javascript:" not in text and item == before


def test_cli_layout_and_legacy_web_delimiters_share_identical_answer_and_sources():
    summary = {
        "answer_draft": "Ý minh họa. [R1]",
        "citations": [citation()],
        "limitations": ["I:abc: Thiếu mẫu cụ thể."],
        "issue_reports": [{"issue_id": "I:abc"}],
    }
    output = SimpleNamespace(
        summary_output=summary, verification_report=None, judge_status="INSUFFICIENT", recovery_info=None
    )
    before = deepcopy(summary)
    cli = render_workflow_display(output)
    web = render_workflow_display(output, web_compatible=True)
    assert (
        cli.index("Câu trả lời")
        < cli.index("Căn cứ pháp lý viện dẫn")
        < cli.index("Kết quả kiểm chứng citation")
        < cli.index("Giới hạn")
    )
    assert "\nNguồn tham khảo\n" in web and "\nKết quả kiểm chứng\n" in web
    assert "\nKết quả kiểm chứng citation\n" not in web
    for text in (cli, web):
        assert summary["answer_draft"] in text
        assert citation()["source_url"] in text
        assert "Thiếu mẫu cụ thể." in text
    assert summary == before


def test_citation_verdicts_keep_true_false_unknown_and_do_not_claim_legal_approval():
    dimensions = {
        k: {"outcome": "UNKNOWN"} for k in ("temporal_validity", "citation_location", "evidence_completeness")
    }
    claims = [
        {"verification_status": "UNVERIFIED", "content_supported": support, "dimensions": dimensions}
        for support in [True, False, None]
    ]
    report = {"run_status": "COMPLETE", "claim_reports": claims}
    before = deepcopy(report)
    text = verification_summary(report)
    assert "Ý 1: đoạn nguồn hỗ trợ nội dung." in text
    assert "Ý 2: đoạn nguồn chưa hỗ trợ đầy đủ nội dung." in text
    assert "Ý 3: chưa xác nhận được đầy đủ" in text
    assert "không tự xác nhận câu trả lời đã đầy đủ" in text
    report["claim_reports"][0]["verification_status"] = "INVALID"
    assert "Ý 1: phát hiện lỗi" in verification_summary(report)
    report["claim_reports"][0]["verification_status"] = "UNVERIFIED"
    assert report == before


def test_duplicate_named_law_condition_list_gap_collapses_without_changing_snapshot():
    from src.applications.tillegal.agents.response.presentation import answer_limitations

    first = (
        "Chưa đủ toàn bộ các khoản/danh mục điều kiện quy định tại Điều 72 Văn bản hợp nhất số 67/VBHN-VPQH năm 2026."
    )
    repeated = (
        "Chưa thu thập đủ toàn bộ các khoản và danh mục điều kiện chi tiết khác quy định tại "
        "Điều 72 Văn bản hợp nhất số 67/VBHN-VPQH năm 2026."
    )
    summary = {"issue_reports": [{"issue_id": "I:abc"}], "limitations": [first, repeated]}
    before = deepcopy(summary)
    assert answer_limitations(summary) == [first]
    assert summary == before
    # Never merge distinct issue scopes, legal identities, years or additional exceptions.
    for other in [
        repeated.replace("Điều 72", "Điều 74"),
        repeated.replace("67/VBHN", "68/VBHN"),
        repeated.replace("2026", "2025"),
        repeated + " Thiếu ngoại lệ.",
    ]:
        summary["limitations"] = [first, other]
        assert len(answer_limitations(summary)) == 2
    summary["limitations"] = ["I:abc: " + first, "I:def: " + repeated]
    assert len(answer_limitations(summary)) == 2
    summary = {"limitations": [first, repeated]}
    assert len(answer_limitations(summary)) == 2

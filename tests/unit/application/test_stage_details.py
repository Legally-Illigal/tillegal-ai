"""Tests for stage detail extraction from graph node deltas."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[3]))

from src.application.services.stage_details import build_stage_detail


def test_query_delta_lists_subqueries():
    detail = build_stage_detail(
        "query",
        {"plan": {"subqueries": [{"text": "Thời hạn bảo hộ nhiếp ảnh?"}, {"text": "Luật 2022 áp dụng?"}]}},
    )
    assert detail is not None
    assert detail["lines"][0] == "Tách thành 2 ý tra cứu"
    assert any("Thời hạn bảo hộ nhiếp ảnh?" in line for line in detail["lines"])


def test_query_delta_with_clarification():
    detail = build_stage_detail("query", {"clarification": "Bạn cần hỏi về loại quyền nào?"})
    assert detail is not None
    assert "làm rõ" in detail["lines"][0]


def test_search_delta_counts_evidence_per_response():
    from pydantic import BaseModel

    class Evidence(BaseModel):
        document_number: str = "36/2009/QH12"

    class Response(BaseModel):
        query: str = "thời hạn bảo hộ nhiếp ảnh"
        evidence: tuple = ()

    detail = build_stage_detail(
        "search",
        {"search_result": {"status": "COMPLETED", "responses": (Response(evidence=(Evidence(), Evidence())),)}},
    )
    assert detail is not None
    assert detail["lines"] == ["“thời hạn bảo hộ nhiếp ảnh” → 2 căn cứ (36/2009/QH12)"]


def test_search_delta_no_match():
    from pydantic import BaseModel

    class Response(BaseModel):
        query: str = "x"
        evidence: tuple = ()

    detail = build_stage_detail(
        "search", {"search_result": {"status": "COMPLETED", "responses": (Response(),)}}
    )
    assert detail is not None
    assert any("0 căn cứ" in line for line in detail["lines"])


def test_judge_sufficient_with_issue_labels():
    plan = {"issues": ["Thời hạn bảo hộ?", "Chuyển tiếp thế nào?"]}
    delta = {
        "judge_carrier": {
            "judge_result": {
                "status": "SUFFICIENT",
                "usable_evidence_ids": ["a", "b", "c"],
                "issue_checks": [
                    {"issue_id": "i1", "coverage": "full", "evidence_ids": ["a", "b"]},
                    {"issue_id": "i2", "coverage": "partial", "evidence_ids": ["c"]},
                ],
                "missing_items": ["văn bản sửa đổi trực tiếp"],
            }
        }
    }
    detail = build_stage_detail("judge", delta, plan=plan)
    assert detail is not None
    assert "đủ căn cứ" in detail["lines"][0]
    assert any("Ý 1 (Thời hạn bảo hộ?)" in line for line in detail["lines"])
    # missing_items chỉ ở mục con, không lặp trong lines
    assert not any("Còn thiếu" in line for line in detail["lines"])
    items = detail.get("items") or []
    assert any(item["title"].startswith("Còn thiếu:") for item in items)
    assert any(item["body"] == "văn bản sửa đổi trực tiếp" for item in items)


def test_judge_insufficient():
    detail = build_stage_detail(
        "judge",
        {"judge_carrier": {"judge_result": {"status": "INSUFFICIENT", "issue_checks": [], "missing_items": []}}},
    )
    assert detail is not None
    assert "chưa đủ căn cứ" in detail["lines"][0]


def test_refine_new_query_and_no_new_query():
    detail = build_stage_detail(
        "refine",
        {"decision": "search", "plan": {"subqueries": [{"text": "Điều 27 sửa đổi 2022"}]}},
    )
    assert detail is not None
    assert any("Truy vấn mới" in line for line in detail["lines"])

    detail = build_stage_detail("refine", {"decision": "summary", "stop_reason": "no_new_query"})
    assert detail is not None
    assert any("Không tìm được truy vấn mới" in line for line in detail["lines"])


def test_verify_counts_claims():
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {"content_supported": True, "claim_text": "Ý khớp nguồn thứ nhất."},
            {"content_supported": True, "claim_text": "Ý khớp nguồn thứ hai."},
            {"content_supported": False, "claim_text": "Hiệu lực từ 2010"},
            # Claim không đánh giá được ngữ nghĩa: phải được đếm theo nhãn hiển thị
            # (từng bị rơi khỏi dòng tổng — "3 đoạn khớp, 1 chưa hỗ trợ" cho 5 mục).
            {
                "content_supported": None,
                "claim_text": "Đoạn thiếu ngữ cảnh thẩm định.",
                "pairs": {"cit-1": {"semantic": {"label": "INSUFFICIENT_CONTEXT"}}},
            },
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    assert detail["lines"][0] == "Kiểm chứng: 2 đoạn khớp nguồn, 1 đoạn không có căn cứ, 1 đoạn thiếu ngữ cảnh"
    assert any("Chưa hỗ trợ trọn vẹn" in line for line in detail["lines"])
    labels = [it["title"].split(" — ", 1)[1] for it in detail["items"]]
    assert sorted(labels) == sorted(["Khớp nguồn", "Khớp nguồn", "Không có căn cứ", "Thiếu ngữ cảnh"])


def test_judge_retry_line():
    detail = build_stage_detail("judge_retry", {"judge_retries": 2})
    assert detail is not None
    assert "lần 2" in detail["lines"][0]


def test_unknown_node_without_signal_returns_none():
    assert build_stage_detail("finalize", {"output": {}}) is None
    assert build_stage_detail("accumulate", {"aggregate": {}}) is None
    assert build_stage_detail("verify_retry", {"nothing": 1}) is None


def test_lines_are_capped():
    plan = {"subqueries": [{"text": f"ý số {i} " + "dài " * 60} for i in range(8)]}
    detail = build_stage_detail("query", {"plan": plan})
    assert detail is not None
    assert len(detail["lines"]) <= 6
    assert all(len(line) <= 140 for line in detail["lines"])


def test_search_items_contain_full_chunk_content():
    from pydantic import BaseModel

    content = "Khoản 2 Điều 5: Thời hạn bảo hộ là 50 năm kể từ ngày công bố." * 20

    class Evidence(BaseModel):
        document_number: str = "36/2009/QH12"
        node_id: str | None = "chapter-v-article-5-clause-2"
        raw_score: float = 0.82
        score_kind: str = "RRF"
        content: str
        chunk_key: str = "chunk-1"

    class Response(BaseModel):
        query: str = "thời hạn bảo hộ"
        evidence: tuple = ()

    detail = build_stage_detail(
        "search",
        {"search_result": {"status": "COMPLETED", "responses": (Response(evidence=(Evidence(content=content),)),)}},
    )
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 1
    assert items[0]["title"].startswith("Điều 5, Khoản 2 · ")
    assert "36/2009/QH12" in items[0]["title"]
    assert "RRF 0.82" in items[0]["title"]
    assert items[0]["body"] == content.strip()
    assert set(items[0]) == {"title", "body"}


def test_search_title_strips_authority_suffix():
    from pydantic import BaseModel

    class Evidence(BaseModel):
        document_number: str = "Thông tư 06/VBHN-BKHCN của Bộ Khoa học và Công nghệ"
        node_id: str | None = "chapter-v-section-1-article-70-clause-1"
        raw_score: float = 0.02
        score_kind: str = "RRF"
        content: str = "nội dung"
        chunk_key: str = "chunk-1"

    class Response(BaseModel):
        query: str = "thủ tục đăng ký nhãn hiệu"
        evidence: tuple = ()

    detail = build_stage_detail(
        "search",
        {"search_result": {"status": "COMPLETED", "responses": (Response(evidence=(Evidence(),)),)}},
    )
    assert detail is not None
    items = detail.get("items") or []
    assert items[0]["title"] == "Điều 70, Khoản 1 · Thông tư 06/VBHN-BKHCN · RRF 0.02"


def test_search_items_dedupe_and_cap():
    from pydantic import BaseModel

    class Evidence(BaseModel):
        document_number: str = "36/2009/QH12"
        content: str = "nội dung chunk"
        chunk_key: str

    class Response(BaseModel):
        query: str = "q"
        evidence: tuple = ()

    evidence = tuple(Evidence(chunk_key=f"c{i}", content=f"nội dung {i}") for i in range(12))
    detail = build_stage_detail(
        "search",
        {"search_result": {"status": "COMPLETED", "responses": (Response(evidence=evidence),)}},
    )
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 12
    assert items[0]["body"].endswith("nội dung 0")


def test_judge_items_include_missing_items_full_text():
    plan = {"issues": ["Thời hạn bảo hộ?"]}
    missing = "Cần văn bản sửa đổi trực tiếp của Luật SHTT 2022 tại Điều 73, Khoản 8."
    delta = {
        "judge_carrier": {
            "judge_result": {
                "status": "INSUFFICIENT",
                "issue_checks": [{"issue_id": "i1", "coverage": "none", "evidence_ids": []}],
                "missing_items": [missing],
            }
        }
    }
    detail = build_stage_detail("judge", delta, plan=plan)
    assert detail is not None
    items = detail.get("items") or []
    assert any(item["body"] == missing for item in items)


def test_query_items_skipped_for_short_subqueries():
    detail = build_stage_detail("query", {"plan": {"subqueries": [{"text": "thủ tục đăng ký nhãn hiệu"}]}})
    assert detail is not None
    assert detail.get("items") in (None, [])


def test_verify_items_include_claim_assessment_and_quote():
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {
                "content_supported": False,
                "verification_status": "INSUFFICIENT_EVIDENCE",
                "original_text": "Hiệu lực của văn bản này là 10 năm.",
                "joint": {
                    "label": "NOT_SUPPORTED",
                    "explanation": "Văn bản không quy định thời hạn hiệu lực.",
                    "quotes": [{"quote": "Điều này có hiệu lực kể từ ngày ký.", "resolution": "RESOLVED"}],
                    "missing_conditions": ["thời hạn hiệu lực cụ thể"],
                },
            },
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 1
    assert items[0]["title"].startswith("Đoạn 1 — Không có căn cứ")
    body = items[0]["body"]
    assert "Đoạn trong bản nháp: Hiệu lực của văn bản này là 10 năm." in body
    assert "Nhận định [Không có căn cứ]: Văn bản không quy định thời hạn hiệu lực." in body
    assert "Trích nguồn: “Điều này có hiệu lực kể từ ngày ký.”" in body
    assert "Điều kiện còn thiếu: thời hạn hiệu lực cụ thể" in body
    assert "Trạng thái kiểm định: Không đủ bằng chứng" in body


def test_verify_single_citation_claim_uses_content_supported_label_and_pairs():
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {
                # Claim 1 trích dẫn: joint=None, semantic nằm trong pairs;
                # nội dung khớp (content_supported=True) nhưng chưa qua kiểm định pháp lý.
                "content_supported": True,
                "verification_status": "UNVERIFIED",
                "original_text": "Nhãn hiệu được bảo hộ 10 năm kể từ ngày cấp.",
                "joint": None,
                "pairs": {
                    "cit-1": {
                        "semantic": {
                            "label": "SUPPORTED",
                            "explanation": "Khoản 1 Điều 27 quy định thời hạn bảo hộ nhãn hiệu.",
                            "quotes": [{"quote": "Nhãn hiệu được bảo hộ từ ngày cấp...", "resolution": "RESOLVED"}],
                        }
                    }
                },
            },
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 1
    # Nhãn khớp dòng tổng "1/1 đoạn khớp nguồn", không phải "Chưa kiểm chứng"
    assert items[0]["title"].startswith("Đoạn 1 — Khớp nguồn")
    body = items[0]["body"]
    assert "Trích dẫn cit-1 [Khớp nguồn]: Khoản 1 Điều 27 quy định thời hạn bảo hộ nhãn hiệu." in body
    assert "Trích nguồn: “Nhãn hiệu được bảo hộ từ ngày cấp...”" in body
    assert "Trạng thái kiểm định: Chưa kiểm chứng" in body


def test_query_and_refine_items_keep_full_subquery_text():
    long_text = "Ý tra cứu rất dài " * 30
    detail = build_stage_detail("query", {"plan": {"subqueries": [{"text": long_text}]}})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 1
    assert items[0]["body"] == long_text.strip()
    assert items[0]["title"] == "Ý tra cứu 1"

    detail = build_stage_detail("refine", {"decision": "search", "plan": {"subqueries": [{"text": long_text}]}})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 1
    assert items[0]["title"] == "Truy vấn mới 1"

    # Text ngắn đã có đủ trong lines → không tạo mục con trùng
    detail = build_stage_detail("refine", {"decision": "search", "plan": {"subqueries": [{"text": "Điều 27"}]}})
    assert detail is not None
    assert detail.get("items") in (None, [])


def test_items_full_no_cap():
    big = "x" * 5000
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {
                "content_supported": True,
                "original_text": f"đoạn {i}",
                "joint": {"label": "SUPPORTED", "explanation": big},
            }
            for i in range(12)
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 12  # không bị chặn số lượng
    assert all("Nhận định [Khớp nguồn]: " + big in item["body"] for item in items)  # body full, không cắt


def test_verify_unverified_claim_lists_gate_reasons_and_stop_note():
    big = "x" * 5000
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {
                "content_supported": True,
                "verification_status": "UNVERIFIED",
                "original_text": "Nhãn hiệu được bảo hộ 10 năm kể từ ngày cấp.",
                "joint": {"label": "SUPPORTED", "explanation": big},
                "dimensions": {
                    "legal_version": {"outcome": "UNKNOWN", "reason_codes": ["LEGAL_VERSION_LINEAGE_UNAVAILABLE"]},
                    "evidence_completeness": {"outcome": "PASS", "reason_codes": []},
                },
                "errors": [{"code": "VERIFY_EXPANSION_TIMEOUT", "stage": "expanded"}],
            }
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 1
    body = items[0]["body"]
    assert "Lý do chưa kiểm chứng:" in body
    assert "Cổng Phiên bản văn bản (chưa chứng minh): không truy được dòng phiên bản của văn bản" in body
    assert "Lỗi kỹ thuật: quá thời gian mở rộng ngữ cảnh" in body
    assert "Vì sao dừng ở đây: Nội dung khớp nguồn về ngữ nghĩa nhưng các cổng pháp lý" in body


def test_verify_verified_claim_has_no_reason_section():
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {
                "content_supported": True,
                "verification_status": "VERIFIED",
                "original_text": "Đoạn đã kiểm chứng trọn vẹn.",
                "joint": {"label": "SUPPORTED", "explanation": "Nguồn hỗ trợ đầy đủ."},
                "dimensions": {"legal_version": {"outcome": "PASS", "reason_codes": []}},
            }
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 1
    body = items[0]["body"]
    assert "Lý do chưa kiểm chứng" not in body
    assert "Vì sao dừng ở đây" not in body


def test_verify_partial_support_claim_is_not_labeled_no_basis():
    """content_supported=False chỉ nghĩa là 'chưa trọn vẹn': claim khớp một phần
    phải mang nhãn 'Khớp một phần', không phải 'Không có căn cứ'."""
    report = {
        "run_status": "COMPLETE",
        "claim_reports": [
            {
                "content_supported": False,
                "verification_status": "INSUFFICIENT_EVIDENCE",
                "original_text": "Nhãn hiệu nông sản cũng phải có khả năng phân biệt.",
                "joint": None,
                "pairs": {
                    "cit-1": {
                        "semantic": {
                            "label": "PARTIALLY_SUPPORTED",
                            "explanation": "Context hỗ trợ vế chung nhưng thiếu vế nông sản.",
                            "quotes": [],
                        }
                    }
                },
            },
            {
                "content_supported": False,
                "verification_status": "INSUFFICIENT_EVIDENCE",
                "original_text": "Đoạn không có căn cứ nào hỗ trợ.",
                "joint": None,
                "pairs": {
                    "cit-2": {
                        "semantic": {
                            "label": "NOT_SUPPORTED",
                            "explanation": "Nguồn nói về chủ đề khác.",
                            "quotes": [],
                        }
                    }
                },
            },
        ],
    }
    detail = build_stage_detail("verify", {"verification_report": report})
    assert detail is not None
    items = detail.get("items") or []
    assert len(items) == 2
    assert items[0]["title"].startswith("Đoạn 1 — Khớp một phần")
    assert items[1]["title"].startswith("Đoạn 2 — Không có căn cứ")
    # Dòng tổng dùng đúng chữ "chưa hỗ trợ trọn vẹn"
    assert any(line.startswith("• Chưa hỗ trợ trọn vẹn:") for line in (detail.get("lines") or []))


def test_recover_stop_and_decision_lines():
    stop = build_stage_detail("recover", {"recovery_stop": "NO_SUPPORTED_RECOVERY_ACTION"})
    assert stop is not None
    assert stop["lines"] == [
        "Khôi phục dừng: Không còn biện pháp phục hồi phù hợp: nội dung đã khớp nguồn, chỉ thiếu chứng cứ "
        "pháp lý khép kín — tra cứu thêm không tạo ra chứng cứ tốt hơn và viết lại bản nháp "
        "không sửa được gì, nên hệ thống hoàn tất trả lời kèm lưu rõ từng đoạn chưa kiểm chứng."
    ]
    decision = build_stage_detail("recover", {"recovery_decision": "post_verify_search"})
    assert decision is not None
    assert decision["lines"] == ["Tiếp tục phục hồi: tra cứu bổ sung căn cứ"]
    # Delta recovery không liên quan gì thì không phát detail
    assert build_stage_detail("recover", {"rounds": 2}) is None


def test_recovery_stop_from_action_nodes_is_surfaced():
    """stop() xảy ra trong post_verify_search (không phải node recover) vẫn phải
    hiện lý do — đây là ca 'Tra cứu bổ sung' rồi im lặng sang 'Hoàn tất'."""
    stopped = build_stage_detail(
        "post_verify_search",
        {"recovery_stop": "NO_NEW_ELIGIBLE_VERIFY_CONTEXT", "recovery_decision": "finalize"},
    )
    assert stopped is not None
    assert stopped["lines"] == ["Khôi phục dừng: Không còn ngữ cảnh đủ điều kiện để kiểm chứng lại."]

    # post_verify_search thành công → báo sẽ chạy lại kiểm chứng
    success = build_stage_detail("post_verify_search", {"recovery_decision": "verify"})
    assert success is not None
    assert success["lines"] == ["Bước phục hồi hoàn tất — chạy lại kiểm chứng với dữ liệu mới"]

    # Dừng sau khi đã tra cứu: hiện truy vấn đã tìm để người đọc biết bước đó làm gì
    searched = build_stage_detail(
        "post_verify_search",
        {
            "recovery_stop": "NO_NEW_ELIGIBLE_VERIFY_CONTEXT",
            "recovery_decision": "finalize",
            "plan": {
                "subqueries": [
                    {"text": "thẩm định nội dung đơn nhãn hiệu Điều 114"},
                    {"text": "phạm vi bảo hộ nhãn hiệu"},
                ]
            },
        },
    )
    assert searched is not None
    assert searched["lines"] == [
        "Đã tra cứu thêm với 2 truy vấn mới: «thẩm định nội dung đơn nhãn hiệu Điều 114»; «phạm vi bảo hộ nhãn hiệu»",
        "Khôi phục dừng: Không còn ngữ cảnh đủ điều kiện để kiểm chứng lại.",
    ]

    # Dừng trước khi tra cứu (không sinh được truy vấn mới) → không nói "đã tra cứu"
    not_searched = build_stage_detail(
        "post_verify_search",
        {"recovery_stop": "NO_NEW_RECOVERY_QUERY", "plan": {"subqueries": [{"text": "truy vấn cũ"}]}},
    )
    assert not_searched is not None
    assert not_searched["lines"] == ["Khôi phục dừng: Không tạo được truy vấn mới hữu ích để tra cứu thêm."]

    # revise_draft dừng vì hết ngân sách cũng phải hiện
    revise_stop = build_stage_detail("revise_draft", {"recovery_stop": "DRAFT_REVISION_BUDGET"})
    assert revise_stop is not None
    assert revise_stop["lines"] == ["Khôi phục dừng: Đã dùng hết số lần viết lại bản nháp cho phép."]

    # verify_retry không có stop/decision → không detail (FE chỉ hiện label bước)
    assert build_stage_detail("verify_retry", {"recovery_counts": {"verify_retries": 1}}) is None

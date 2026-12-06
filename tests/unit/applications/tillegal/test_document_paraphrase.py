from copy import deepcopy
from hashlib import sha256

import pytest

from src.applications.tillegal.agents.response.grounding import commencement_support


def source(content, *, number="99/2020/TT-BTC", kind="Thông tư"):
    return {
        "content": content,
        "content_sha256": sha256(content.encode()).hexdigest(),
        "source_document_id": "source",
        "retrieval_chunk_id": "chunk",
        "document_binding": {"document_number": number, "document_type": kind},
        "effective_from": "2099-01-01",
    }


@pytest.mark.parametrize(
    "content,claim,kind,number,value",
    [
        (
            "Thông tư này có hiệu lực thi hành từ ngày 15 tháng 3 năm 2015.",
            "Văn bản có hiệu lực từ ngày 15/03/2015.",
            "Thông tư",
            "99/2020/TT-BTC",
            "2015-03-15",
        ),
        (
            "Nghị định này có hiệu lực kể từ ngày 01 tháng 01 năm 2020.",
            "Ngày bắt đầu hiệu lực của văn bản là 01/01/2020.",
            "Nghị định",
            "76/2019/NĐ-CP",
            "2020-01-01",
        ),
        (
            "Quyết định này có hiệu lực từ 29/02/2024.",
            "Theo nguồn trích dẫn, văn bản có hiệu lực từ ngày 29/02/2024.",
            "Quyết định",
            "5/2024/QĐ-TTg",
            "2024-02-29",
        ),
        (
            "Nghị định này có hiệu lực từ 01 tháng 01 năm 2020; "
            "thay thế văn bản về tài chính đối với đơn vị sự nghiệp.",
            "Văn bản có hiệu lực từ ngày 01/01/2020.",
            "Nghị định",
            "76/2019/NĐ-CP",
            "2020-01-01",
        ),
    ],
)
def test_paraphrase_is_bound_to_specific_passage_not_metadata(content, claim, kind, number, value):
    native = source(content, kind=kind, number=number)
    fact = commencement_support(claim, [("E:fixture", native)])[0]
    assert fact["value"] == value and fact["value"] != native["effective_from"]
    assert fact["quote"] == content[fact["start"] : fact["end"]]
    assert fact["content_sha256"] == native["content_sha256"]
    assert fact["legal_validity"] == "UNVERIFIED"


@pytest.mark.parametrize(
    "claim",
    [
        "Văn bản có hiệu lực từ ngày 01/01/2099.",
        "Văn bản hiện đang có hiệu lực từ ngày 15/03/2015.",
        "Văn bản còn hiệu lực ngày 15/03/2015.",
        "Văn bản có hiệu lực từ ngày 15/03/2015 và hiện nay doanh nghiệp phải áp dụng.",
        "Văn bản có hiệu lực từ ngày 15/03/2015; thay thế văn bản khác.",
        "Thông tư 100/2020/TT-BTC có hiệu lực từ ngày 15/03/2015.",
        "Nghị định 99/2020/TT-BTC có hiệu lực từ ngày 15/03/2015.",
    ],
)
def test_unbound_date_current_law_or_replacement_additions_are_rejected(claim):
    assert not commencement_support(
        claim, [("E:fixture", source("Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015."))]
    )


@pytest.mark.parametrize(
    "content",
    [
        "Thông tư này không có hiệu lực từ ngày 15 tháng 3 năm 2015.",
        "Không đúng: Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015.",
        "Sửa đổi như sau: Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015.",
        "Thông tư này có hiệu lực sau 45 ngày kể từ ngày ký.",
        "Nếu đủ điều kiện, Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015.",
        "Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015 đối với doanh nghiệp mới.",
        "Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015. Riêng Điều 2 có hiệu lực sau.",
        "Thông tư này có hiệu lực từ ngày 31 tháng 2 năm 2015.",
        "Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015. Thông tư này có hiệu lực từ ngày 20 tháng 3 năm 2015.",
        "Thông tư số 100/2020/TT-BTC có hiệu lực từ ngày 15 tháng 3 năm 2015.",
    ],
)
def test_negation_qualification_relative_dates_and_other_documents_do_not_prove_fact(content):
    assert not commencement_support("Văn bản có hiệu lực từ ngày 15/03/2015.", [("E:fixture", source(content))])


def test_content_hash_and_wrong_citation_are_not_bypassed():
    native = source("Thông tư này có hiệu lực từ ngày 15 tháng 3 năm 2015.")
    wrong_hash = deepcopy(native)
    wrong_hash["content_sha256"] = "0" * 64
    claim = "Văn bản có hiệu lực từ ngày 15/03/2015."
    assert not commencement_support(claim, [("E:fixture", wrong_hash)])
    assert not commencement_support(claim, [("E:other", source("Cơ quan có trách nhiệm hướng dẫn thi hành."))])

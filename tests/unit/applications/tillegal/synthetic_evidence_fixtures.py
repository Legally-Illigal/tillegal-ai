"""Hand-authored regression data; no DB snapshot, model trace, credentials or PII."""

from hashlib import sha256


def document_chunks():
    rows = [{"id": str(i), "ordinal": i, "content": "Phần mở đầu không liên quan"} for i in range(173)]
    rows[53]["content"] = "Gia hạn hiệu lực văn bằng bảo hộ: điều kiện và thời hạn."
    rows[54]["content"] = "Gia hạn hiệu lực văn bằng bảo hộ: thủ tục nộp đơn."
    rows[172]["content"] = "Thông tư này có hiệu lực thi hành từ ngày 25 tháng 5 năm 2007."
    return rows


def commencement_case():
    content = (
        "Giấy chứng nhận đăng ký nhãn hiệu có hiệu lực từ ngày cấp đến hết mười năm kể từ ngày nộp đơn, "
        "có thể gia hạn nhiều lần liên tiếp, mỗi lần mười năm."
    )
    native = {
        "content": content,
        "content_sha256": sha256(content.encode()).hexdigest(),
        "source_document_id": "synthetic-law",
        "retrieval_chunk_id": "synthetic-article-93-6",
        "effective_from": "2006-07-01",
        "source_metadata": {"document_attributes": {"docNum": "50/2005/QH11", "docType": {"name": "Luật"}}},
    }
    value = {"carrier": {"adapted": {"evidence_map": {"E1": {"native": native}}}}}
    output = {
        "units": [
            {
                "text": "Văn bản có hiệu lực từ ngày 01/07/2006. " + content,
                "issue_ids": ["I1"],
                "evidence_ids": ["E1"],
                "statement_type": "application",
            }
        ],
        "limitations": [],
        "abstain": False,
    }
    return value, output

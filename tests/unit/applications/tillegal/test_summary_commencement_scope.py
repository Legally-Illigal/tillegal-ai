from copy import deepcopy
from hashlib import sha256

from src.applications.tillegal.agents.response.grounding import remove_unsupported_commencement
from tests.unit.applications.tillegal.synthetic_evidence_fixtures import commencement_case


def saved():
    return commencement_case()


def test_saved_claim_removes_only_unsupported_law_date():
    value, output = saved()
    result = remove_unsupported_commencement(output, value)
    assert result["units"][0]["text"] == output["units"][0]["text"].split(". ", 1)[1]
    assert result["units"][0]["evidence_ids"] == output["units"][0]["evidence_ids"]
    assert not result["abstain"]


def test_explicit_cited_commencement_passage_is_kept():
    value, output = saved()
    eid = output["units"][0]["evidence_ids"][0]
    entry = deepcopy(value["carrier"]["adapted"]["evidence_map"][eid])
    entry["native"]["content"] = "Luật này có hiệu lực thi hành từ ngày 01 tháng 07 năm 2006."
    entry["native"]["content_sha256"] = sha256(entry["native"]["content"].encode()).hexdigest()
    value["carrier"]["adapted"]["evidence_map"]["commencement"] = entry
    assert "01/07/2006" not in remove_unsupported_commencement(output, value)["units"][0]["text"]
    output["units"][0]["evidence_ids"].append("commencement")
    assert remove_unsupported_commencement(output, value) == output

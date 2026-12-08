import asyncio

import pytest

from src.application.services.document_selection import select_chunks
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.response.adapter import adapt_judge, select_context, validate_native
from src.applications.tillegal.agents.response.schemas import SummaryError, validate_llm_output
from src.applications.tillegal.agents.search.agent import search
from tests.unit.applications.tillegal.synthetic_evidence_fixtures import document_chunks
from tests.unit.applications.tillegal.test_document_lookup import STATUS, options, service
from tests.unit.applications.tillegal.test_judge_native import response


@pytest.mark.parametrize("number", ["01/2007/TT-BKHCN", "65/2023/NĐ-CP"])
def test_present_advice_is_not_historical_lookup(number):
    kind = "Thông tư" if "TT-" in number else "Nghị định"
    p = understand(f"Theo nội dung {kind} {number}, hiện nay doanh nghiệp phải làm gì?")
    assert all(q["purpose"] != "document_lookup" for q in p["subqueries"])


def test_source_scoped_objective_selection_general_and_no_fallback():
    rows = [{"id": str(i), "ordinal": i, "content": "Phần mở đầu không liên quan"} for i in range(25)]
    rows[20]["content"] = "Điều 27. Thời hạn đăng ký là ba ngày"
    rows[21]["content"] = "Điều 270. Thời hạn khác"
    assert select_chunks(rows, "nội dung Điều 27", 10) == [rows[20]]
    assert not select_chunks(rows, "tàu ngầm", 10)
    assert len(select_chunks(rows, "thời hạn đăng ký", 1)) == 1


def test_real_renewal_snapshot_selection():
    rows = document_chunks()
    selected = select_chunks(rows, "Nội dung quy định về gia hạn hiệu lực văn bằng bảo hộ", 10)
    assert {53, 54} <= {r["ordinal"] for r in selected}
    assert len(selected) <= 10 and sum(len(r["content"]) for r in selected) <= 24000
    commencement = select_chunks(rows, "Thông tư 01/2007/TT-BKHCN có hiệu lực từ ngày nào?", 10)
    assert 172 in {r["ordinal"] for r in commencement}


def test_description_guard_is_enforced_even_without_context_gap_argument():
    state = asyncio.run(search(understand(STATUS), service(), options()))
    round_ = make_search_round(state, round_id="r1", round_index=0, request_id="guard", options=options())
    aggregate = accumulate_rounds([round_], request_id="guard", canonical_plan=understand(STATUS), options=options())
    adapted = adapt_rounds(aggregate)
    value = adapt_judge(NativeJudgeResult(adapted, response(adapted), {}))
    _, projected = validate_native(value)
    selected, context, gaps = select_context(value, projected)
    assert gaps and context["context_gaps"] and selected[0]["document_scope"]["included_chunks"] == 1
    eid = selected[0]["evidence_id"]
    unit = {
        "text": selected[0]["content"],
        "issue_ids": [value["query_plan"]["issues"][0]["issue_id"]],
        "evidence_ids": [eid],
        "statement_type": "source_statement",
    }
    output = {"units": [unit], "abstain": False, "limitations": []}
    validate_llm_output(output, value, [eid])
    unit["statement_type"] = "application"
    with pytest.raises(SummaryError, match="SUMMARY_CONTEXT_SCOPE_REQUIRED"):
        validate_llm_output(output, value, [eid])
    unit["statement_type"] = "source_statement"
    unit["text"] = "Văn bản đang có hiệu lực, doanh nghiệp phải áp dụng."
    with pytest.raises(SummaryError, match="SUMMARY_CONTEXT_SCOPE_REQUIRED"):
        validate_llm_output(output, value, [eid])
    from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent

    unit["text"] = selected[0]["content"]
    output["limitations"] = ["Văn bản đang có hiệu lực, doanh nghiệp phải áp dụng."]
    rejected = SummaryAgent(FixtureSummaryProvider(output)).summarize(value)
    assert rejected["status"] == "DRAFT_UNVERIFIED" and rejected["claims"]
    assert output["limitations"][0] not in rejected["limitations"]
    assert output["limitations"][0] not in rejected["display_response"]


def test_same_topic_source_cannot_support_replacement_claim():
    from tests.unit.applications.tillegal.test_summary_native import output as summary_output
    from tests.unit.applications.tillegal.test_summary_native import value as summary_value

    v = summary_value()
    v["question"] = "Văn bản nào thay thế Thông tư 01/2007/TT-BKHCN?"
    v["query_plan"]["issues"][0]["text"] = "Tìm chứng cứ văn bản thay thế Thông tư 01/2007/TT-BKHCN"
    result = summary_output(v)
    result["units"][0]["text"] = "Văn bản cùng chủ đề thay thế văn bản được hỏi."
    with pytest.raises(SummaryError, match="SUMMARY_CONTEXT_SCOPE_REQUIRED"):
        validate_llm_output(result, v, v["judge_result"]["usable_evidence_ids"])

import asyncio
from copy import deepcopy
from hashlib import sha256

import pytest

from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.search.agent import search
from src.applications.tillegal.agents.verify.adapter import bind_native
from src.applications.tillegal.agents.verify.context import ContextBuilder
from src.applications.tillegal.agents.verify.contracts import VerifyError
from tests.unit.applications.tillegal.test_document_lookup import Documents, options, service
from tests.unit.applications.tillegal.test_judge_native import response


def draft():
    class ExplicitDate(Documents):
        async def resolve(self, target, request):
            source, rows, observation = await super().resolve(target, request)
            text = "Thông tư này có hiệu lực thi hành từ ngày 15 tháng 3 năm 2015."
            rows[0].update(content=text, content_sha256=sha256(text.encode()).hexdigest())
            return source, rows, observation

    question = "Thông tư 01/2007/TT-BKHCN có hiệu lực từ ngày nào?"
    state = asyncio.run(search(understand(question), service(ExplicitDate()), options()))
    round_ = make_search_round(state, round_id="r1", round_index=0, request_id="bound", options=options())
    adapted = adapt_rounds(
        accumulate_rounds([round_], request_id="bound", canonical_plan=understand(question), options=options())
    )
    carrier = NativeJudgeResult(adapted, response(adapted), {})
    value = adapt_judge(carrier)
    unit = {
        "text": "Văn bản có hiệu lực từ ngày 15/03/2015.",
        "statement_type": "source_statement",
        "issue_ids": [value["query_plan"]["issues"][0]["issue_id"]],
        "evidence_ids": [value["judge_result"]["usable_evidence_ids"][0]],
    }
    result = SummaryAgent(FixtureSummaryProvider({"units": [unit], "limitations": [], "abstain": False})).summarize(
        value
    )
    assert result["status"] == "DRAFT_UNVERIFIED"
    return result, carrier


def test_rendered_fact_rebinds_at_verify_and_does_not_grant_temporal_proof():
    summary, carrier = draft()
    bind_native(summary, carrier)
    support = summary["claims"][0]["evidence_support"][0]
    assert support["legal_validity"] == "UNVERIFIED" and support["value"] == "2015-03-15"
    contexts, pairs, errors = ContextBuilder().build(summary["claims"][0], summary["citations"])
    assert contexts and not errors
    assert all(p["dimensions"]["temporal_validity"].outcome == "UNKNOWN" for p in pairs.values())


@pytest.mark.parametrize(
    "field,value", [("value", "2099-01-01"), ("quote", "Nguồn khác"), ("start", 1), ("content_sha256", "0" * 64)]
)
def test_fact_binding_tampering_is_rejected(field, value):
    summary, carrier = draft()
    changed = deepcopy(summary)
    changed["claims"][0]["evidence_support"][0][field] = value
    with pytest.raises(VerifyError):
        bind_native(changed, carrier)

"""Lenient RefineProposal parsing for the verify repair-search planner."""

import pytest

from src.applications.tillegal.agents.query.refine import RefineProposal
from src.applications.tillegal.agents.verify.repair_search import parse_proposal


def _candidate(n, issue="I:1"):
    return {"text": f"truy vấn bổ sung {n}", "purpose": "lookup", "issue_ids": [issue]}


def test_over_generated_candidates_are_capped_at_four():
    raw = '{"candidates": [' + ",".join(
        __import__("json").dumps(_candidate(i), ensure_ascii=False) for i in range(6)
    ) + '], "reason_code": "GAP_SEARCH"}'

    proposal = parse_proposal(raw)

    assert isinstance(proposal, RefineProposal)
    assert len(proposal.candidates) == 4
    assert proposal.reason_code == "GAP_SEARCH"


def test_invalid_candidates_are_skipped():
    raw = (
        '{"candidates": ['
        '{"text": "", "purpose": "lookup", "issue_ids": ["I:1"]},'
        '{"text": "hợp lệ", "purpose": "lookup", "issue_ids": ["I:1"]},'
        '{"text": "sai purpose", "purpose": "unknown", "issue_ids": ["I:1"]}'
        '], "reason_code": "GAP_SEARCH"}'
    )

    proposal = parse_proposal(raw)

    assert [c.text for c in proposal.candidates] == ["hợp lệ"]


def test_missing_reason_code_is_derived():
    proposal = parse_proposal('{"candidates": [' + __import__("json").dumps(_candidate(1), ensure_ascii=False) + "]}")
    assert proposal.reason_code == "GAP_SEARCH"

    empty = parse_proposal('{"candidates": []}')
    assert empty.reason_code == "NO_SEARCHABLE_GAP" and empty.candidates == []


def test_non_dict_output_is_rejected():
    with pytest.raises(ValueError):
        parse_proposal('"just a string"')

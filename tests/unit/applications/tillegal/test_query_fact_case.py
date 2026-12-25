"""Case-only source-span recovery; unquotable facts are dropped, not fatal."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from src.applications.tillegal.agents.query.semantic import SemanticQueryAgent, restore_fact_case


def analyze(question, facts):
    payload = {
        "intent": "legal_question",
        "scope_confidence": "certain",
        "domain": "unknown",
        "facts": facts,
        "issues": [{"issue": "nhãn hiệu", "search_query": "nhãn hiệu"}],
        "missing_information": [],
        "temporal_mentions": [],
        "clarification": None,
    }
    provider = AsyncMock(return_value=json.dumps(payload, ensure_ascii=False))
    result = asyncio.run(SemanticQueryAgent(provider, "fixture/model").understand(question))
    provider.assert_awaited_once()
    return result


def test_recovers_both_saved_failure_patterns():
    question = "Tại ngày hôm nay, tôi có nhãn hiệu. Công ty chưa nộp đơn."
    result = analyze(
        question,
        [
            {"text": "tại ngày hôm nay, tôi có nhãn hiệu", "source_quote": "tại ngày hôm nay, tôi có nhãn hiệu"},
            {"text": "công ty chưa nộp đơn", "source_quote": "Công ty chưa nộp đơn"},
        ],
    )
    assert result["facts"] == [
        {"text": "Tại ngày hôm nay, tôi có nhãn hiệu", "source_quote": "Tại ngày hôm nay, tôi có nhãn hiệu"},
        {"text": "Công ty chưa nộp đơn", "source_quote": "Công ty chưa nộp đơn"},
    ]


@pytest.mark.parametrize(
    "text,quote",
    [
        ("công ty", "công ty"),
        ("Công ty", "công ty"),
    ],
)
def test_ambiguous_case_match_is_dropped_not_fatal(text, quote):
    # The exact quote never occurs in the question (ambiguous casing), so the
    # fact is dropped; grounding stays strict without a 502.
    question = "Công ty có nhãn hiệu. CÔNG TY chưa nộp đơn."
    assert analyze(question, [{"text": text, "source_quote": quote}])["facts"] == []


@pytest.mark.parametrize(
    "text,quote",
    [
        ("Cong ty", "Cong ty"),
        ("Công  ty", "Công  ty"),
        ("Công ty!", "Công ty!"),
        ("Công ty đã nộp đơn", "Công ty đã nộp đơn"),
    ],
)
def test_changes_beyond_case_are_dropped(text, quote):
    assert analyze("Công ty chưa nộp đơn nhãn hiệu.", [{"text": text, "source_quote": quote}])["facts"] == []


def test_paraphrased_text_with_verbatim_quote_is_normalised_to_the_quote():
    result = analyze("Công ty chưa nộp đơn nhãn hiệu.", [{"text": "Doanh nghiệp", "source_quote": "Công ty"}])
    assert result["facts"] == [{"text": "Công ty", "source_quote": "Công ty"}]


def test_exact_facts_stay_unchanged_even_when_repeated():
    fact = {"text": "Công ty", "source_quote": "Công ty"}
    assert analyze("Công ty có nhãn hiệu. Công ty chưa nộp đơn.", [fact])["facts"] == [fact]


def test_casefold_expansion_preserves_original_offsets_and_boundaries():
    value = {"facts": [{"text": "strasse", "source_quote": "STRASSE"}]}
    assert restore_fact_case(value, "ß Straße")["facts"] == [{"text": "Straße", "source_quote": "Straße"}]
    value = {"facts": [{"text": "s", "source_quote": "S"}]}
    assert restore_fact_case(value, "ß")["facts"] == [{"text": "s", "source_quote": "S"}]


@pytest.mark.parametrize("value", [None, [], {"facts": None}, {"facts": [None, {"text": 1}]}])
def test_malformed_data_is_left_for_existing_validator(value):
    assert restore_fact_case(value, "Công ty") == value

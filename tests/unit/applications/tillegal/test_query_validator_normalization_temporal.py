"""Regression and anti-hallucination tests for Query Agent fact normalization and Vietnamese temporal spans."""

import asyncio
import json
import unicodedata
from unittest.mock import AsyncMock

import pytest

from src.applications.tillegal.agents.query.context import classify_model_time, parse_context
from src.applications.tillegal.agents.query.schemas import StatedFact
from src.applications.tillegal.agents.query.semantic import QueryAnalysisError, SemanticQueryAgent


def run_semantic(question: str, *, facts=None, temporal_mentions=None, issues=None):
    payload = {
        "intent": "legal_question",
        "scope_confidence": "certain",
        "domain": "unknown",
        "facts": facts or [],
        "issues": issues
        or [{"issue": "Quyền tác giả và trích dẫn", "search_query": "quyền tác giả trích dẫn ghi tên tác giả"}],
        "missing_information": [],
        "temporal_mentions": temporal_mentions or [],
        "clarification": None,
    }
    provider = AsyncMock(return_value=json.dumps(payload, ensure_ascii=False))
    plan = asyncio.run(SemanticQueryAgent(provider, "fixture/model").understand(question))
    provider.assert_awaited_once()
    return plan


# --- Positive / Regression: Safe surface normalization for facts ---


def test_real_case_trailing_period_difference_in_fact_is_accepted():
    question = "Tôi đã ghi tên tác giả và nguồn sách. Như vậy có vi phạm bản quyền không?"
    fact = {
        "text": "Tôi đã ghi tên tác giả và nguồn sách",
        "source_quote": "Tôi đã ghi tên tác giả và nguồn sách.",
    }
    plan = run_semantic(question, facts=[fact])
    # restore_fact_case matches on the surface-normalized span (edge punctuation
    # stripped), so the fact grounds to the question span without the period.
    assert plan["facts"] == [
        {"text": "Tôi đã ghi tên tác giả và nguồn sách", "source_quote": "Tôi đã ghi tên tác giả và nguồn sách"}
    ]


@pytest.mark.parametrize(
    "question,text,quote",
    [
        (
            "Tôi đã ghi tên tác giả và nguồn sách.",
            "  Tôi đã ghi tên tác giả và nguồn sách  ",
            "Tôi   đã ghi tên tác giả và nguồn sách.",
        ),
        (
            'Tôi ghi chú: “Tôi đã ghi tên tác giả và nguồn sách!”',
            "Tôi đã ghi tên tác giả và nguồn sách",
            '“Tôi đã ghi tên tác giả và nguồn sách!”',
        ),
        (
            "Tôi đã ghi tên tác giả và nguồn sách; sau đó đăng lên mạng.",
            "Tôi đã ghi tên tác giả và nguồn sách,",
            "Tôi đã ghi tên tác giả và nguồn sách;",
        ),
        (
            "Tôi đã ghi tên tác giả và nguồn sách?",
            "'Tôi đã ghi tên tác giả và nguồn sách:'",
            '"Tôi đã ghi tên tác giả và nguồn sách?"',
        ),
        (
            "Tôi đã ghi tên tác giả và nguồn sách.",
            unicodedata.normalize("NFD", "Tôi đã ghi tên tác giả và nguồn sách"),
            unicodedata.normalize("NFC", "Tôi đã ghi tên tác giả và nguồn sách."),
        ),
        (
            "Tôi đã ghi tên tác giả và nguồn sách.",
            "tôi đã ghi tên tác giả và nguồn sách",
            "tôi đã ghi tên tác giả và nguồn sách.",
        ),
    ],
)
def test_safe_surface_variants_in_facts_are_accepted(question, text, quote):
    plan = run_semantic(question, facts=[{"text": text, "source_quote": quote}])
    assert len(plan["facts"]) == 1


# --- Positive / Regression: Vietnamese spelled-out temporal / relative spans ---


@pytest.mark.parametrize(
    "phrase,expected_role",
    [
        ("Tám tháng sau", "relative_reference"),
        ("hai năm trước", "relative_reference"),
        ("mười hai tháng sau", "relative_reference"),
        ("hai mươi mốt ngày tới", "relative_reference"),
        ("chín mươi chín ngày nữa", "relative_reference"),
        ("nửa năm sau", "relative_reference"),
        ("vài tuần trước", "relative_reference"),
        ("một vài tháng gần đây", "relative_reference"),
        ("hai quý vừa qua", "relative_reference"),
        ("một năm rưỡi sau", "relative_reference"),
        ("nửa tháng", "duration"),
        ("một năm rưỡi", "duration"),
        ("vài tháng", "duration"),
        ("một vài tuần", "duration"),
        ("hai mươi tư giờ", "duration"),
        ("hai mươi lăm năm", "duration"),
    ],
)
def test_vietnamese_spelled_temporal_spans_preserved_without_guessing_iso_date(phrase, expected_role):
    question = f"{phrase}, tôi mới phát hiện bài viết bị sao chép thì có khởi kiện được không?"
    references, temporal = parse_context(question)
    matching = [item for item in temporal if item.text == phrase]
    assert len(matching) == 1
    assert matching[0].role == expected_role
    assert matching[0].iso_date is None
    assert classify_model_time(phrase, question, references, temporal) == "time"

    plan = run_semantic(question, temporal_mentions=[phrase])
    assert phrase in plan["temporal_scope"]
    assert any(item["text"] == phrase and item["iso_date"] is None for item in plan["temporal_context"])


@pytest.mark.parametrize("mention", ["tám tháng sau", "TÁM THÁNG SAU"])
def test_temporal_mention_case_insensitive_match_is_accepted(mention):
    question = "Tám tháng sau, tôi mới phát hiện bài viết bị sao chép thì có khởi kiện được không?"
    references, temporal = parse_context(question)
    assert classify_model_time(mention, question, references, temporal) == "time"

    plan = run_semantic(question, temporal_mentions=[mention])
    assert mention in plan["temporal_scope"]
    assert any(item["text"] == "Tám tháng sau" and item["iso_date"] is None for item in plan["temporal_context"])


# --- Negative / Anti-hallucination: Facts ---


@pytest.mark.parametrize(
    "question,text,quote",
    [
        # Paraphrase / added detail
        (
            "Tôi đã ghi tên tác giả và nguồn sách.",
            "Tôi đã ghi đầy đủ tên tác giả và nguồn sách",
            "Tôi đã ghi tên tác giả và nguồn sách.",
        ),
        (
            "Tôi đã ghi tên tác giả và nguồn sách.",
            "Tôi đã trích dẫn đúng quy định",
            "Tôi đã ghi tên tác giả và nguồn sách.",
        ),
        # Negation flip / subject swap
        (
            "Công ty không vi phạm hợp đồng.",
            "Công ty vi phạm hợp đồng",
            "Công ty không vi phạm hợp đồng.",
        ),
        (
            "Người mua đã thanh toán đủ tiền.",
            "Người bán đã thanh toán đủ tiền",
            "Người mua đã thanh toán đủ tiền.",
        ),
        # Altered inner numbers / money / duration / inner punctuation
        (
            "Tôi đã đặt cọc 10 triệu đồng.",
            "Tôi đã đặt cọc 100 triệu đồng",
            "Tôi đã đặt cọc 10 triệu đồng.",
        ),
        (
            "Tôi đã làm việc được 8 tháng.",
            "Tôi đã làm việc được 6 tháng",
            "Tôi đã làm việc được 8 tháng.",
        ),
        (
            "Số tiền phạt là 10.000.000 đồng.",
            "Số tiền phạt là 10,000,000 đồng",
            "Số tiền phạt là 10.000.000 đồng.",
        ),
        (
            "Theo Điều 35.1 hợp đồng đã ký.",
            "Theo Điều 351 hợp đồng đã ký",
            "Theo Điều 35.1 hợp đồng đã ký.",
        ),
    ],
)
def test_altered_text_with_verbatim_quote_is_healed_to_the_quote(question, text, quote):
    # heal_fact_drift runs before validation: whenever the quote occurs verbatim
    # in the question, text is rewritten to it, so no altered content survives —
    # the fact grounds to the exact question span instead of failing the run.
    plan = run_semantic(question, facts=[{"text": text, "source_quote": quote}])
    assert plan["facts"] == [{"text": quote, "source_quote": quote}]


def test_fabricated_fact_absent_from_question_is_dropped():
    # Neither text nor quote occurs in the question: the fact is dropped (strict
    # grounding without a 502), not silently accepted.
    plan = run_semantic(
        "Tôi đã ghi tên tác giả và nguồn sách.",
        facts=[
            {"text": "Tôi đã xin phép tác giả bằng văn bản", "source_quote": "Tôi đã xin phép tác giả bằng văn bản"}
        ],
    )
    assert plan["facts"] == []


def test_punctuation_only_fact_is_dropped():
    # heal_fact_drift removes facts whose quote is absent from the question
    # before validation, so punctuation-only noise disappears instead of
    # failing the run; direct StatedFact construction still rejects it.
    plan = run_semantic("Tôi đã ghi tên tác giả và nguồn sách.", facts=[{"text": "...", "source_quote": "!!!"}])
    assert plan["facts"] == []


def test_stated_fact_rejects_punctuation_only_strings():
    with pytest.raises(ValueError, match="Facts must be exact source spans"):
        StatedFact(text="...", source_quote=".")


# --- Negative / Anti-hallucination: Temporal ---


@pytest.mark.parametrize(
    "mention",
    [
        "sáu tháng sau",
        "hai năm trước",
        "2025-08-26",
        "26/08/2025",
        "2025",
        "phát hiện sự việc",
    ],
)
def test_hallucinated_or_guessed_temporal_mentions_are_rejected(mention):
    question = "Tám tháng sau tôi mới phát hiện sự việc thì còn thời hiệu khởi kiện không?"
    with pytest.raises(QueryAnalysisError, match="QUERY_ANALYSIS_INVALID_RESPONSE"):
        run_semantic(question, temporal_mentions=[mention])


def test_model_cannot_sneak_guessed_concrete_date_into_search_query():
    question = "Tám tháng sau tôi mới phát hiện sự việc thì còn thời hiệu khởi kiện không?"
    with pytest.raises(QueryAnalysisError, match="QUERY_ANALYSIS_INVALID_RESPONSE"):
        run_semantic(
            question,
            temporal_mentions=["Tám tháng sau"],
            issues=[{"issue": "Thời hiệu khởi kiện", "search_query": "thời hiệu khởi kiện ngày 26/08/2025"}],
        )

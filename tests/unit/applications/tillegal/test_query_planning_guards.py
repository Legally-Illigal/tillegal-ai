"""Runtime Query grounding regressions; no evaluation datasets or live I/O."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from src.applications.tillegal.agents.query.schemas import SemanticAnalysis
from src.applications.tillegal.agents.query.semantic import SemanticQueryAgent


def model_output(query="điều kiện có hiệu lực hợp đồng", **changes):
    return {
        "intent": "legal_question",
        "scope_confidence": "certain",
        "domain": "unknown",
        "facts": [],
        "issues": [{"issue": "Điều kiện có hiệu lực", "search_query": query}],
        "missing_information": [],
        "temporal_mentions": [],
        "clarification": None,
        **changes,
    }


def run(question, data):
    completion = AsyncMock(return_value=json.dumps(data, ensure_ascii=False))
    plan = asyncio.run(SemanticQueryAgent(completion, "fixture/model").understand(question))
    return plan, completion


def test_semantic_provider_schema_excludes_intent_that_runtime_already_rejects():
    plan, completion = run("Hợp đồng dân sự có hiệu lực khi nào?", model_output())
    assert completion.call_args.kwargs["schema"]["properties"]["intent"]["enum"] == ["legal_question", "off_topic"]
    # Public compatibility schema stays unchanged, including exact lookup.
    assert SemanticAnalysis.model_json_schema()["properties"]["intent"]["enum"] == [
        "quote_lookup",
        "legal_question",
        "off_topic",
    ]
    assert plan["intent"] == "legal_question"


def test_single_objective_preserves_user_article_clause_and_document_identity():
    question = "Tôi muốn kiểm tra khoản 1 Điều 117 Bộ luật Dân sự 91/2015/QH13 có đúng như bài viết không?"
    plan, _ = run(question, model_output("điều kiện có hiệu lực Điều 117"))
    query = plan["subqueries"][0]["text"]
    assert all(reference in query for reference in ("khoản 1", "Điều 117", "91/2015/QH13"))
    assert query.count("Điều 117") == 1
    assert plan["original"] == question


def test_no_citation_invention_for_ordinary_question():
    plan, _ = run("Hợp đồng dân sự có hiệu lực khi nào?", model_output())
    assert plan["subqueries"][0]["text"] == "điều kiện có hiệu lực hợp đồng"


def test_fully_unaccented_rewrite_falls_back_to_deterministic_plan():
    # GLM behind vLLM batching occasionally strips Vietnamese diacritics from
    # search queries, which destroys BM25 recall against the indexed corpus.
    question = "Đơn đăng ký nhãn hiệu theo Thông tư 06/VBHN-BKHCN phải có những nội dung gì?"
    plan, _ = run(question, model_output(query="don dang ky nhan hieu phai co noi dung gi"))
    assert "SEMANTIC_QUERY_FOLDED_FALLBACK" in plan["planning_warnings"]
    assert plan["analysis_method"] == "deterministic"
    assert plan["subqueries"][0]["text"].startswith("Đơn đăng ký nhãn hiệu")


def test_accented_rewrite_passes_through_unchanged():
    question = "Đơn đăng ký nhãn hiệu theo Thông tư 06/VBHN-BKHCN phải có những nội dung gì?"
    plan, _ = run(question, model_output(query="nội dung đơn đăng ký nhãn hiệu"))
    assert "SEMANTIC_QUERY_FOLDED_FALLBACK" not in plan["planning_warnings"]
    assert plan["analysis_method"] == "llm"


def off_topic_output():
    data = model_output(query="phạm vi tư vấn pháp luật sở hữu trí tuệ")
    data["intent"] = "off_topic"
    data["direct_reply"] = "TilLegal chỉ hỗ trợ pháp luật sở hữu trí tuệ Việt Nam."
    return data


def test_document_citation_overrides_off_topic_short_circuit():
    # The model cannot know what a cited instrument contains (recent local
    # resolutions are beyond its knowledge); scope is decided by the corpus.
    question = (
        "Theo Nghị quyết 58/2026/NQ-HĐND của Hà Nội, doanh nghiệp được đánh giá hiệu quả sau hỗ trợ "
        "theo những tiêu chí nào?"
    )
    plan, _ = run(question, off_topic_output())
    assert "DOCUMENT_CITATION_OVERRIDES_SCOPE" in plan["planning_warnings"]
    assert plan["intent"] == "legal_question"
    assert plan["direct_reply"] is None
    assert plan["subqueries"][0]["text"].startswith("Theo Nghị quyết 58/2026/NQ-HĐND")


def test_off_topic_without_document_citation_still_short_circuits():
    plan, _ = run("Hôm nay thời tiết thế nào?", off_topic_output())
    assert plan["intent"] == "off_topic"
    assert "DOCUMENT_CITATION_OVERRIDES_SCOPE" not in plan["planning_warnings"]
    assert plan["direct_reply"] == "TilLegal chỉ hỗ trợ pháp luật sở hữu trí tuệ Việt Nam."


def test_off_topic_uncertain_scope_defers_to_retrieval():
    data = off_topic_output()
    data["scope_confidence"] = "uncertain"
    question = "Doanh nghiệp được hỗ trợ xong đánh giá hiệu quả theo những tiêu chí nào?"
    plan, _ = run(question, data)
    assert "SCOPE_UNCERTAIN_PROCEED" in plan["planning_warnings"]
    assert plan["intent"] == "legal_question"
    assert plan["direct_reply"] is None
    assert plan["issues"] == [item["text"] for item in plan["subqueries"]]
    assert plan["search_objectives"] == [
        {"query_index": index, "issue_indices": [index]} for index in range(len(plan["issues"]))
    ]


def test_legal_question_uncertain_scope_proceeds_with_hidden_flag():
    data = model_output()
    data["scope_confidence"] = "uncertain"
    plan, _ = run("Hợp đồng dân sự có hiệu lực khi nào?", data)
    assert "SCOPE_UNCERTAIN_PROCEED" in plan["planning_warnings"]
    assert plan["intent"] == "legal_question"
    assert plan["analysis_method"] == "llm"
    assert plan["issues"] == ["Điều kiện có hiệu lực"]


def test_multiple_objectives_do_not_receive_unrelated_citations():
    data = model_output(
        issues=[
            {"issue": "Hợp đồng", "search_query": "Điều 117 hợp đồng"},
            {"issue": "Lao động", "search_query": "Điều 35 nghỉ việc"},
        ]
    )
    plan, _ = run("Tôi hỏi Điều 117 Bộ luật Dân sự và Điều 35 Bộ luật Lao động thì sao?", data)
    assert "Điều 35" not in plan["subqueries"][0]["text"]
    assert "Điều 117" not in plan["subqueries"][1]["text"]


@pytest.mark.parametrize(
    "facts,expected",
    [
        # Quote verbatim in the question: heal_fact_drift rewrites text to the
        # exact span, so even inner-punctuation drift between text and quote is
        # grounded instead of failing the run.
        (
            [{"text": "chuyển, tiền", "source_quote": "chuyển tiền"}],
            [{"text": "chuyển tiền", "source_quote": "chuyển tiền"}],
        ),
        # Quote absent from the question: the fact is dropped; losing one
        # context item beats a 502 for the whole consultation.
        ([{"text": "đã chuyển khoản", "source_quote": "đã chuyển khoản"}], []),
    ],
)
def test_facts_ground_to_the_question_or_are_dropped_never_fatal(facts, expected):
    completion = AsyncMock(return_value=json.dumps(model_output(facts=facts)))
    plan = asyncio.run(
        SemanticQueryAgent(completion, "fixture/model").understand("Tôi đã chuyển tiền nhưng không nhận hàng.")
    )
    assert plan["facts"] == expected


def test_trimmed_or_padded_fact_spans_are_healed_to_the_exact_quote():
    data = model_output(
        facts=[
            {
                "text": "xác định thiết kế bao bì sản phẩm có được bảo hộ",
                "source_quote": "thiết kế bao bì sản phẩm có được bảo hộ",
            }
        ]
    )
    question = (
        "Công ty tôi cần tư vấn: xác định thiết kế bao bì sản phẩm có được bảo hộ như kiểu dáng công nghiệp không."
    )
    plan, _ = run(question, data)
    assert plan["facts"] == [
        {"text": "thiết kế bao bì sản phẩm có được bảo hộ", "source_quote": "thiết kế bao bì sản phẩm có được bảo hộ"}
    ]


def test_query_prompt_v10_clarify_vague_locks_scope_and_legal_term_mapping():
    from src.applications.tillegal.agents.query.prompts import PROMPT_VERSION, SYSTEM_PROMPT

    assert PROMPT_VERSION == "query-semantic-v10-clarify-vague"
    assert "chuyên về Sở hữu trí tuệ Việt Nam" in SYSTEM_PROMPT
    assert "KHÔNG PHẢI sở hữu trí tuệ" in SYSTEM_PROMPT
    assert "phạm vi tư vấn pháp luật sở hữu trí tuệ" in SYSTEM_PROMPT
    assert "ba mươi ngày" in SYSTEM_PROMPT
    assert "NGUYÊN DẤU" in SYSTEM_PROMPT
    assert "58/2026/NQ-HĐND" in SYSTEM_PROMPT
    # Three-state scope design: uncertain never gates retrieval.
    assert 'scope_confidence="uncertain"' in SYSTEM_PROMPT
    assert "KHÔNG CHẮC THÌ KHÔNG CHẶN" in SYSTEM_PROMPT
    # v9: legal-terminology concept expansion for analytical questions.
    assert "THUẬT NGỮ PHÁP LUẬT SHTT chuẩn" in SYSTEM_PROMPT
    assert "đối tượng không được bảo hộ" in SYSTEM_PROMPT
    assert "KHÔNG gộp cả câu thành một subquery lặp lại nguyên văn" in SYSTEM_PROMPT
    # v10: vague follow-ups ask for clarification instead of planning into abstain.
    assert "ưu tiên clarification hỏi đúng đối tượng/tình huống" in SYSTEM_PROMPT
    assert "ít nhất một khái niệm pháp lý SHTT cụ thể" in SYSTEM_PROMPT


def test_semantic_query_scopes_ip_legal_question_and_rejects_out_of_scope_off_topic():
    ip_q = "Nhãn hiệu của tôi bị người khác đăng ký trùng thì có thể phản đối thế nào?"
    plan, completion = run(
        ip_q,
        model_output(
            query="phản đối đơn đăng ký nhãn hiệu trùng",
            issues=[
                {
                    "issue": "thủ tục phản đối đơn đăng ký nhãn hiệu trùng",
                    "search_query": "phản đối đơn đăng ký nhãn hiệu trùng",
                }
            ],
        ),
    )
    assert plan["intent"] == "legal_question"
    assert "OFF_TOPIC_SHORT_CIRCUIT" not in plan["planning_warnings"]
    assert "Sở hữu trí tuệ" in completion.call_args.kwargs["system"]

    non_ip_plan, _ = run(
        "Nhà cũ tại Cần Thơ chưa có chống sét nhưng được yêu cầu lắp bổ sung thì phải làm gì?",
        model_output(
            intent="off_topic",
            direct_reply=(
                "TilLegal chỉ hỗ trợ tư vấn pháp luật Sở hữu trí tuệ Việt Nam nên chưa thể "
                "trả lời câu hỏi về xây dựng. Bạn có câu hỏi nào về quyền tác giả, sáng chế, "
                "nhãn hiệu hay kiểu dáng công nghiệp cần tra cứu không?"
            ),
            issues=[
                {
                    "issue": "phạm vi tư vấn pháp luật sở hữu trí tuệ",
                    "search_query": "phạm vi tư vấn pháp luật sở hữu trí tuệ",
                }
            ],
        ),
    )
    assert non_ip_plan["intent"] == "off_topic"
    assert "OFF_TOPIC_SHORT_CIRCUIT" in non_ip_plan["planning_warnings"]

    off_plan, _ = run(
        "Nấu phở bò như thế nào cho ngon?",
        model_output(
            intent="off_topic",
            direct_reply="TilLegal là trợ lý tư vấn pháp luật Sở hữu trí tuệ Việt Nam nên không hỗ trợ nấu ăn.",
            issues=[
                {
                    "issue": "phạm vi tư vấn pháp luật sở hữu trí tuệ",
                    "search_query": "phạm vi tư vấn pháp luật sở hữu trí tuệ",
                }
            ],
        ),
    )
    assert off_plan["intent"] == "off_topic"
    assert "OFF_TOPIC_SHORT_CIRCUIT" in off_plan["planning_warnings"]

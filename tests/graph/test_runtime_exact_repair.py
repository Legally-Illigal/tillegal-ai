import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from postgrest.exceptions import APIError

from src.application.services.exact_lookup import ExactLookupError, select_provision, select_source
from src.application.services.retrieval_service import RetrievalService
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.query.exact import ExactTarget, exact_target
from src.applications.tillegal.agents.response.renderer import render_display_response, safe_source_url
from src.applications.tillegal.agents.search.agent import SearchOptions, search
from src.integrations.database.repositories.rpc import (
    DatabaseRepositoryError,
    SupabaseRpcRepository,
    classify_read_error,
)

QUESTION = "Tra cứu khoản 1 Điều 4 Quyết định 103/2026/QĐ-UBND của UBND Thành phố Cần Thơ"
CORPUS = Path(__file__).parents[1] / "fixtures/shared_supabase/exact_lookup_corpus.json"
TARGET_ID = "418e813d-d240-4465-98c8-92d4a1df0027"
OPTIONS = SearchOptions(mode="bm25", top_k=10, as_of_date="2026-12-18", allowed_usage_policies=("EXPERIMENTAL_ONLY",))


# Pinned from the verified Git LF blob; never derived from the file under test.
CORPUS_SHA256 = "b0451600721f28e8cec797ed6bf6c5e216e569a8838b40bd1325e0e85a4f9cdc"


def normalized_checksum(content: bytes) -> str:
    return hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()


def test_fixture_checksum_is_newline_independent():
    lf = CORPUS.read_bytes().replace(b"\r\n", b"\n")
    crlf = lf.replace(b"\n", b"\r\n")
    assert lf != crlf
    assert normalized_checksum(lf) == normalized_checksum(crlf) == CORPUS_SHA256


def test_fixture_checksum_detects_content_change():
    original = CORPUS.read_bytes()
    changed = original.replace(TARGET_ID.encode(), b"00000000-0000-0000-0000-000000000000", 1)
    assert changed != original
    assert json.loads(changed) != json.loads(original)
    assert normalized_checksum(original) == CORPUS_SHA256
    assert normalized_checksum(changed) != CORPUS_SHA256


@pytest.fixture(scope="module")
def frozen():
    assert normalized_checksum(CORPUS.read_bytes()) == CORPUS_SHA256
    return json.loads(CORPUS.read_text(encoding="utf8"))["tables"]


def resolve_frozen(tables, target, request):
    source = select_source(tables["source_documents"], target, request)
    (structure,) = [s["id"] for s in tables["document_structures"] if s["source_document_id"] == source["id"]]

    def rows(name):
        return [r for r in tables[name] if r["document_structure_id"] == structure]

    selected, binding = select_provision(
        rows("document_nodes"),
        rows("document_blocks"),
        rows("retrieval_chunks"),
        target,
        request.top_k,
        source=source,
        structure_id=structure,
    )
    return source, selected, binding


@pytest.mark.parametrize("punctuation", [".", "?"])
def test_exact_search_and_rounds(frozen, punctuation):
    async def resolve(target, request):
        return resolve_frozen(frozen, target, request)

    service = RetrievalService(None, None, None, None, lambda _: (), exact_lookup=SimpleNamespace(resolve=resolve))
    plan = understand(QUESTION + punctuation)
    assert plan["intent"] == "quote_lookup" and len(plan["issues"]) == 1
    state = asyncio.run(search(plan, service, OPTIONS))
    (group,) = state["evidence"]
    chunk = group.evidence
    assert str(chunk.retrieval_chunk_id) == TARGET_ID and chunk.score_kind == "EXACT_MATCH"
    assert chunk.source_url and chunk.hash_check == "MATCHED_STORED"
    assert group.occurrences[0].issue_indices == (0,)
    rounds = [
        make_search_round(state, round_id=f"r{i}", round_index=i, request_id="req", options=OPTIONS) for i in range(2)
    ]
    result = accumulate_rounds(rounds, request_id="req", canonical_plan=plan, options=OPTIONS)
    (evidence,) = result.evidence_store.values()
    assert [o.round_index for o in evidence.occurrences] == [0, 1]
    assert all(o.issue_ids == tuple(result.issue_map) for o in evidence.occurrences)


@pytest.mark.parametrize(
    ("query", "options", "code"),
    [
        (QUESTION.replace(" của UBND Thành phố Cần Thơ", ""), OPTIONS, "SOURCE_AMBIGUOUS"),
        (QUESTION.replace("103/", "99999/"), OPTIONS, "SOURCE_UNRESOLVED"),
        (QUESTION.replace("Điều 4", "Điều 400"), OPTIONS, "LOCATOR_UNRESOLVED"),
        (QUESTION.replace("khoản 1", "khoản 100"), OPTIONS, "LOCATOR_UNRESOLVED"),
        (QUESTION, OPTIONS.model_copy(update={"allowed_usage_policies": ("OTHER",)}), "POLICY_EXCLUDED"),
        (
            QUESTION,
            OPTIONS.model_copy(update={"as_of_date": __import__("datetime").date(2026, 1, 1)}),
            "TEMPORAL_EXCLUDED",
        ),
    ],
)
def test_exact_gaps(frozen, query, options, code):
    with pytest.raises(ExactLookupError, match=code):
        resolve_frozen(frozen, exact_target(query), options)


def test_hierarchy_and_budget():
    target = exact_target(QUESTION.replace("khoản 1", "điểm a khoản 1"))
    nodes = [
        dict(node_id=i, parent_node_id=p, kind=k, label=label)
        for i, p, k, label in [
            ("a", None, "article", "Điều 4: Mục tiêu"),
            ("aa", None, "article", "Điều 40"),
            ("c", "a", "clause", "Khoản 1"),
            ("cc", "a", "clause", "Khoản 10"),
            ("p", "c", "point", "Điểm a"),
            ("pp", "cc", "point", "Điểm a"),
            ("other", "aa", "point", "Điểm a"),
        ]
    ]
    blocks = [dict(block_id=i, node_id=i, block_type="text", content="abc def") for i in ("p", "pp", "other")]
    chunks = []
    for i, b, start, end in [(1, "p", 0, 3), (2, "p", 4, 7), (3, "pp", 0, 7), (4, "other", 0, 7)]:
        chunks.append(
            dict(
                id=i,
                ordinal=i,
                node_id=b,
                metadata={"block_spans": [dict(block_id=b, content_start=start, content_end=end)]},
            )
        )
    import hashlib

    labels = {node["node_id"]: node["label"] for node in nodes}
    source = {
        "id": "s",
        "title": "Nguồn",
        "document_number": target.number,
        "document_type": target.document_type,
        "issuing_authority": target.authority,
    }
    for i, block in enumerate(blocks):
        block.update(ordinal=i, start_offset=i * 10, end_offset=i * 10 + 7)
    for chunk in chunks:
        spans = chunk["metadata"]["block_spans"]
        span = spans[0]
        block = next(b for b in blocks if b["block_id"] == span["block_id"])
        chain = []
        current = chunk["node_id"]
        while current:
            chain.append(labels[current])
            current = next(n["parent_node_id"] for n in nodes if n["node_id"] == current)
        breadcrumb = " > ".join(["Nguồn", *reversed(chain)])
        body = block["content"][span["content_start"] : span["content_end"]]
        content = breadcrumb + " > " + body
        chunk.update(
            source_document_id="s",
            document_structure_id="x",
            block_id=block["block_id"],
            chunk_type="text",
            content=content,
            content_sha256=hashlib.sha256(content.encode()).hexdigest(),
            start_offset=block["start_offset"],
            end_offset=block["end_offset"],
        )
        chunk["metadata"].update(breadcrumb=breadcrumb, block_ids=[block["block_id"]], context_block_ids=[])

    def select(values, budget):
        return select_provision(nodes, blocks, values, target, budget, source=source, structure_id="x")[0]

    assert [chunk["id"] for chunk in select(chunks, 2)] == [1, 2]
    with pytest.raises(ExactLookupError, match="EVIDENCE_BUDGET"):
        select(chunks, 1)
    with pytest.raises(ExactLookupError, match="INCOMPLETE_EVIDENCE"):
        select(chunks[1:], 2)


def test_merged_clause_chunk_binds_point_and_clause_targets():
    """A clause-anchored merged group must satisfy exact lookup for its points."""
    nodes = [
        dict(node_id=i, parent_node_id=p, kind=k, label=label)
        for i, p, k, label in [
            ("a", None, "article", "Điều 4: Mục tiêu"),
            ("c", "a", "clause", "Khoản 1"),
            ("p1", "c", "point", "Điểm a"),
            ("p2", "c", "point", "Điểm b"),
            ("s", "a", "clause", "Khoản 2"),
        ]
    ]
    blocks = [dict(block_id=i, node_id=n, block_type="paragraph", content=text) for i, n, text in [
        ("lead", "c", "1. Các hệ số:"),
        ("b1", "p1", "a) Hệ số gốc."),
        ("b2", "p2", "b) Hệ số khác."),
        ("bx", "s", "2. Khoản khác."),
    ]]
    source = {
        "id": "s",
        "title": "Nguồn",
        "document_number": "103/2026/QĐ-UBND",
        "document_type": "quyết định",
        "issuing_authority": None,
    }
    breadcrumb = "Nguồn > Điều 4: Mục tiêu > Khoản 1"
    span_blocks = ["lead", "b1", "b2"]
    body = "\n\n".join(next(b["content"] for b in blocks if b["block_id"] == bid) for bid in span_blocks)
    for i, block in enumerate(blocks):
        block.update(ordinal=i, start_offset=i * 100, end_offset=i * 100 + len(block["content"]))
    last = blocks[-2]  # b2, the last block the merged group spans
    merged = dict(
        id="m1",
        ordinal=0,
        node_id="c",
        block_id="lead",
        chunk_type="text",
        source_document_id="s",
        document_structure_id="x",
        content=f"{breadcrumb} > {body}",
        content_sha256=hashlib.sha256(f"{breadcrumb} > {body}".encode()).hexdigest(),
        start_offset=blocks[0]["start_offset"],
        end_offset=last["end_offset"],
        metadata={
            "breadcrumb": breadcrumb,
            "block_ids": span_blocks,
            "context_block_ids": [],
            "block_spans": [dict(block_id=bid, content_start=0, content_end=len(
                next(b["content"] for b in blocks if b["block_id"] == bid))) for bid in span_blocks],
        },
    )
    foreign = dict(
        id="f1",
        ordinal=1,
        node_id="s",
        block_id="bx",
        chunk_type="paragraph",
        source_document_id="s",
        document_structure_id="x",
        content="Nguồn > Điều 4: Mục tiêu > Khoản 2 > 2. Khoản khác.",
        content_sha256=hashlib.sha256("Nguồn > Điều 4: Mục tiêu > Khoản 2 > 2. Khoản khác.".encode()).hexdigest(),
        start_offset=200,
        end_offset=300,
        metadata={
            "breadcrumb": "Nguồn > Điều 4: Mục tiêu > Khoản 2",
            "block_ids": ["bx"],
            "context_block_ids": [],
            "block_spans": [dict(block_id="bx", content_start=0, content_end=13)],
        },
    )

    def select(point):
        target = ExactTarget("103/2026/QĐ-UBND", "4", "1", point, "quyết định", None)
        return select_provision(nodes, blocks, [merged, foreign], target, 5, source=source, structure_id="x")

    # Point-level citation resolves through the merged clause-anchored chunk.
    selected, binding = select("a")
    assert [chunk["id"] for chunk in selected] == ["m1"]
    assert binding["point"] == "a" and binding["provision_node_id"] == "p1"
    # Clause-level citation binds the same merged chunk.
    selected, _ = select(None)
    assert [chunk["id"] for chunk in selected] == ["m1"]
    # The foreign sibling clause still raises when it touches target blocks.
    foreign["metadata"]["block_spans"][0]["block_id"] = "b1"
    with pytest.raises(ExactLookupError, match="OWNERSHIP_MISMATCH"):
        select(None)


def test_citation_url_and_rpc(caplog):
    url = "https://example.org/document?id=4"
    result = {"answer_draft": "Trả lời", "citations": [{"citation_id": "C1", "title": "Tên", "source_url": url}]}
    assert url in render_display_response(result)
    for value in (
        None,
        "javascript:alert(1)",
        "https://u:p@example.org",
        "https://x.test/a\nb",
        "https://[",
        "file:///tmp",
    ):
        assert safe_source_url(value) is None
    assert classify_read_error(httpx.ReadTimeout("hidden"))["timeout_type"] == "ReadTimeout"
    assert classify_read_error(APIError({"code": "PGRST202", "message": "hidden"}))["category"] == "MISSING_RPC"

    class Broken:
        def rpc(self, *args):
            raise httpx.ConnectError("secret payload")

    with pytest.raises(DatabaseRepositoryError) as failure:
        asyncio.run(SupabaseRpcRepository(Broken()).call_rpc("safe_rpc", {}))
    assert "secret" not in str(failure.value) and "secret" not in caplog.text
    assert caplog.records[-1].database_diagnostic["category"] == "CONNECTION_FAILURE"


def test_compiled_graph_carries_exact_source_to_display(frozen):
    from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
    from src.applications.tillegal.agents.query.refine import QueryRefiner
    from src.applications.tillegal.graphs.display import render_workflow_display
    from src.framework.runtime.execution_context import ExecutionContext
    from src.multi_round_bootstrap import create_multi_round_workflow
    from src.query_search_bootstrap import QuerySearch

    async def resolve(target, request):
        return resolve_frozen(frozen, target, request)

    async def unexpected_refine(**kwargs):
        pytest.fail("A sufficient first round should not refine")

    service = RetrievalService(None, None, None, None, lambda _: (), exact_lookup=SimpleNamespace(resolve=resolve))
    flow = create_multi_round_workflow(
        QuerySearch(service, OPTIONS),
        judge_provider=FixtureJudge(1),
        summary_provider=FixtureSummary(),
        refiner=QueryRefiner(unexpected_refine, "fixture/refine"),
    )
    output = asyncio.run(flow.execute(QUESTION + "?", ExecutionContext(run_id="exact-test", request_id="exact-test")))
    assert output.stop_reason == "judge_sufficient"
    (citation,) = output.summary_output["citations"]
    assert citation["chunk_id"] == TARGET_ID
    assert citation["source_url"] and citation["source_url"] in render_workflow_display(output)

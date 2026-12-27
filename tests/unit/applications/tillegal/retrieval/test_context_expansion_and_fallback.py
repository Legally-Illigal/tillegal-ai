"""Unit tests for safe Hybrid->BM25 fallback, parallel execution, warmup, and Context Expansion."""

import asyncio
import hashlib
import time
from copy import deepcopy
from datetime import date
from uuid import UUID

from src.application.services.retrieval_service import RetrievalService
from src.application.services.vbpl_markdown_indexing_service import tokenize_sparse_text
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.search.agent import SearchOptions
from src.applications.tillegal.agents.search.agent import search as search_agent
from src.applications.tillegal.retrieval.context_expansion import (
    ContextExpansionConfig,
    InternalReference,
    extract_article_prefix,
    extract_internal_references,
)
from src.applications.tillegal.retrieval.document_models import SparseSearchHit
from src.applications.tillegal.retrieval.hybrid_models import HybridConfig, HybridRetrievalResponse
from src.applications.tillegal.retrieval.reranking_models import PairScores, RerankConfig
from tests.unit.applications.tillegal.retrieval.test_contracts import request
from tests.unit.applications.tillegal.retrieval.test_dense_service import FakeEncoder
from tests.unit.applications.tillegal.retrieval.test_hybrid_service import SelectedChunks, hybrid_service
from tests.unit.applications.tillegal.retrieval.test_service import (
    FakeIndex,
    FakeSources,
    FakeSparse,
    chunk_row,
    source_row,
)


def _make_chunk(cid: int, *, node_id: str, content: str, doc_id: int = 10, ordinal: int = 1) -> dict:
    row = chunk_row(cid)
    row["source_document_id"] = str(UUID(int=doc_id))
    row["node_id"] = node_id
    row["ordinal"] = ordinal
    row["content"] = content
    row["content_sha256"] = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return row


class PatternChunks:
    """Fake ChunkReader supporting both get_by_ids and find_by_node_patterns."""

    def __init__(self, rows: list[dict]):
        self.rows = {UUID(str(r["id"])): r for r in rows}
        self.pattern_calls: list[tuple[UUID, tuple[str, ...]]] = []

    async def get_by_ids(self, ids: tuple[UUID, ...]) -> tuple[dict, ...]:
        return tuple(deepcopy(self.rows[cid]) for cid in ids if cid in self.rows)

    async def find_by_node_patterns(
        self, source_document_id: UUID, node_like_patterns: tuple[str, ...], *, limit: int = 80
    ) -> tuple[dict, ...]:
        self.pattern_calls.append((source_document_id, node_like_patterns))
        out = [
            deepcopy(r)
            for r in sorted(self.rows.values(), key=lambda x: x.get("ordinal", 0))
            if UUID(str(r["source_document_id"])) == source_document_id
        ]
        return tuple(out[:limit])


def test_hybrid_falls_back_cleanly_to_bm25_when_dense_not_configured():
    sparse = FakeSparse(
        (
            SparseSearchHit(retrieval_chunk_id=UUID(int=1), score=7.2),
            SparseSearchHit(retrieval_chunk_id=UUID(int=2), score=5.4),
        )
    )
    chunks = SelectedChunks()
    sources = FakeSources(source_row(effective_from=None, source_id="vbpl", source_record_id="demo", language="vi"))
    svc = RetrievalService(
        sparse,
        chunks,
        sources,
        FakeIndex(),
        tokenize_sparse_text,
        dense_retriever=None,
        query_embedder=None,
        dense_indexes=None,
        hybrid_config=HybridConfig(fallback_to_bm25=True),
    )
    result = asyncio.run(svc.search(request(mode="hybrid", top_k=2)))
    assert isinstance(result, HybridRetrievalResponse)
    assert result.status == "OK" and result.error is None
    assert [e.retrieval_chunk_id.int for e in result.evidence] == [1, 2]
    assert result.fusion.fallback_reason == "DENSE_NOT_CONFIGURED"
    assert any(w.code == "HYBRID_FALLBACK_TO_BM25" for w in result.warnings)
    assert HybridRetrievalResponse.model_validate_json(result.model_dump_json()) == result


def test_hybrid_rerank_survives_dense_fallback_to_bm25():
    class DummyScorer:
        async def score_pairs(self, query, passages):
            return PairScores(
                scores=tuple(float(i) for i in range(len(passages))),
                truncated=(False,) * len(passages),
                cold=False,
                load_seconds=0.0,
                inference_seconds=0.0,
            )

    sparse = FakeSparse(
        (
            SparseSearchHit(retrieval_chunk_id=UUID(int=1), score=7.2),
            SparseSearchHit(retrieval_chunk_id=UUID(int=2), score=5.4),
        )
    )
    svc = RetrievalService(
        sparse,
        SelectedChunks(),
        FakeSources(source_row(effective_from=None, source_id="vbpl", source_record_id="demo", language="vi")),
        FakeIndex(),
        tokenize_sparse_text,
        rerank_config=RerankConfig(enabled=True, candidate_pool=10),
        pair_scorer=DummyScorer(),
    )
    result = asyncio.run(svc.search(request(mode="hybrid", top_k=2)))
    assert result.status == "OK"
    assert result.fusion.fallback_reason == "DENSE_NOT_CONFIGURED"
    assert result.reranking.status == "APPLIED"
    assert [e.retrieval_chunk_id.int for e in result.evidence] == [2, 1]


def test_hybrid_executes_bm25_and_dense_in_parallel():
    svc, sparse, dense, *_ = hybrid_service()
    orig_sparse = sparse.search
    orig_dense = dense.search

    async def slow_sparse(req):
        await asyncio.sleep(0.15)
        return await orig_sparse(req)

    async def slow_dense(req):
        await asyncio.sleep(0.15)
        return await orig_dense(req)

    sparse.search = slow_sparse
    dense.search = slow_dense

    started = time.perf_counter()
    result = asyncio.run(svc.search(request(mode="hybrid", top_k=2)))
    elapsed = time.perf_counter() - started
    assert result.status == "OK"
    assert result.fusion.execution == "PARALLEL"
    # Parallel should finish well under the 0.30s sequential sum
    assert elapsed < 0.27


def test_retrieval_service_warmup_and_cold_start_timeout():
    class ColdEncoder(FakeEncoder):
        def __init__(self):
            super().__init__()
            self.is_loaded = False
            self.warmed = False

        async def warmup(self):
            self.warmed = True
            self.is_loaded = True
            return True

    enc = ColdEncoder()
    svc, *_ = hybrid_service(encoder=enc, timeout=30)
    assert svc._effective_timeout() == 90.0
    status = asyncio.run(svc.warmup())
    assert status == {"query_embedder": True} and enc.warmed is True
    assert svc._effective_timeout() == 30


def test_reference_extraction_internal_vs_external():
    assert extract_article_prefix("chapter-ii-section-1-article-25-clause-1-point-a") == (
        "chapter-ii-section-1-article-25",
        "25",
    )
    text = (
        "Chủ sở hữu các quyền quy định tại Điều 20 và khoản 3 Điều 19 của Luật này, "
        "và áp dụng điểm đ khoản 1 Điều này. "
        "Không áp dụng Điều 99 của Nghị định 17/2023/NĐ-CP."
    )
    refs = extract_internal_references(text, current_article="39")
    assert InternalReference(article="20") in refs
    assert InternalReference(article="19", clause="3") in refs
    assert InternalReference(article="39", clause="1", point="dd") in refs
    # External statute reference must be filtered out
    assert all(r.article != "99" for r in refs)


def test_sibling_and_cross_reference_expansion_dedup_and_caps():
    rows = [
        # Seed chunk: Điều 25 Khoản 1 Điểm a (references Điều 20 của Luật này)
        _make_chunk(
            1,
            node_id="chapter-ii-article-25-clause-1-point-a",
            content=(
                "Luật SHTT > Điều 25 > Khoản 1 > Điểm a > "
                "a) Tự sao chép một bản không xâm phạm quyền tại Điều 20 của Luật này."
            ),
            ordinal=10,
        ),
        # Footnote header that should be skipped
        _make_chunk(
            2,
            node_id="chapter-ii-article-25",
            content="Luật SHTT > Điều 25 > Chú thích 65: Điều này được sửa đổi.",
            ordinal=8,
        ),
        # Sibling point b
        _make_chunk(
            3,
            node_id="chapter-ii-article-25-clause-1-point-b",
            content="Luật SHTT > Điều 25 > Khoản 1 > Điểm b > b) Sao chép hợp lý phục vụ nghiên cứu.",
            ordinal=11,
        ),
        # Sibling top-level exception clause 2 (MUST be prioritized over sibling points!)
        _make_chunk(
            4,
            node_id="chapter-ii-article-25-clause-2",
            content="Luật SHTT > Điều 25 > Khoản 2 > 2. Không được mâu thuẫn với việc khai thác bình thường.",
            ordinal=25,
        ),
        # Cross-referenced Điều 20 Khoản 1
        _make_chunk(
            5,
            node_id="chapter-ii-article-20-clause-1",
            content="Luật SHTT > Điều 20 > Khoản 1 > 1. Quyền tài sản bao gồm làm tác phẩm phái sinh.",
            ordinal=5,
        ),
        # Article 2 (must NOT accidentally match Điều 20!)
        _make_chunk(
            6,
            node_id="chapter-i-article-2-clause-1",
            content="Luật SHTT > Điều 2 > Khoản 1 > Đối tượng áp dụng.",
            ordinal=1,
        ),
        # Tampered sibling (bad SHA-256 must be rejected)
        {
            **_make_chunk(
                7,
                node_id="chapter-ii-article-25-clause-3",
                content="Luật SHTT > Điều 25 > Khoản 3 > Tampered.",
                ordinal=26,
            ),
            "content_sha256": "0" * 64,
        },
    ]
    chunks = PatternChunks(rows)
    sparse = FakeSparse((SparseSearchHit(retrieval_chunk_id=UUID(int=1), score=8.0),))
    src = source_row(effective_from=None, source_id="vbpl", source_record_id="demo", language="vi")
    src["id"] = str(UUID(int=10))
    svc = RetrievalService(
        sparse,
        chunks,
        FakeSources(src),
        FakeIndex(),
        tokenize_sparse_text,
        context_expansion_config=ContextExpansionConfig(
            enabled=True,
            max_siblings_per_article=2,
            max_cross_ref_chunks_per_ref=1,
            max_total_expanded_chunks=3,
        ),
    )

    resp = asyncio.run(svc.search(request(mode="bm25", top_k=5)))
    assert resp.status == "OK"
    assert [e.retrieval_chunk_id.int for e in resp.evidence] == [1]

    expanded_ids = [e.retrieval_chunk_id.int for e in resp.expanded_evidence]
    # Must contain cross-ref Điều 20 (5), prioritized exception Khoản 2 (4), and sibling point b (3)
    assert 5 in expanded_ids
    assert 4 in expanded_ids
    # Must NOT duplicate seed (1), footnote (2), wrong article-2 (6), or tampered chunk (7)
    assert 1 not in expanded_ids
    assert 2 not in expanded_ids
    assert 6 not in expanded_ids
    assert 7 not in expanded_ids
    # Must respect max_total_expanded_chunks=3
    assert len(expanded_ids) <= 3
    # Verify SearchAgent forwards expanded_evidence into SearchState
    plan = understand("Sao chép một bản để nghiên cứu có giới hạn gì?")
    state = asyncio.run(
        search_agent(
            plan,
            svc,
            SearchOptions(
                mode="bm25",
                top_k=5,
                as_of_date=date(2026, 11, 15),
                allowed_usage_policies=("EXPERIMENTAL_ONLY",),
            ),
        )
    )
    state_ids = {item.evidence.retrieval_chunk_id.int for item in state["evidence"]}
    assert {1, 4, 5}.issubset(state_ids)

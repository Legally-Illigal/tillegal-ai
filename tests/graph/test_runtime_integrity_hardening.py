from hashlib import sha256
from uuid import UUID

import pytest
from pydantic import SecretStr, ValidationError

from src.application.services.exact_lookup import ExactLookupError, select_provision
from src.applications.tillegal.agents.query.exact import ExactTarget
from src.applications.tillegal.ingestion.crawler.parsers.legal_markdown import _make_chunks
from src.applications.tillegal.retrieval.contracts import ExactLookupResponse, RetrievalResponse, UnifiedEvidence
from src.applications.tillegal.retrieval.hybrid_models import HybridConfig, HybridRetrievalResponse
from src.integrations.database.repositories.parsed_document_repository import DocumentBlockWrite, DocumentNodeWrite
from src.integrations.database.supabase.project_identity import check_exact_database_identity
from tests.unit.applications.tillegal.retrieval.test_contracts import evidence, response


def exact_wire():
    data = evidence(node_id="article-1", block_id="b").model_dump()
    binding = dict(
        source_document_id=data["source_document_id"],
        document_structure_id=data["document_structure_id"],
        document_number="1/2025/QĐ-X",
        document_type="Quyết định",
        authority="Cơ quan",
        article="1",
        provision_node_id="article-1",
    )
    data.update(
        raw_score=1.0,
        score_kind="EXACT_MATCH",
        exact_binding=binding,
        content_sha256=sha256(data["content"].encode()).hexdigest(),
    )
    wire = response().model_dump()
    wire.update(
        status="OK",
        selected_index_name="structured-provision-v1",
        strategy="structured_exact_v1",
        exact_binding=binding,
        evidence=[data],
    )
    return wire


def test_exact_contract_round_trip():
    parsed = ExactLookupResponse.model_validate(exact_wire())
    assert ExactLookupResponse.model_validate_json(parsed.model_dump_json()) == parsed
    assert parsed.evidence[0].exact_binding == parsed.exact_binding


@pytest.mark.parametrize("mode", ["bm25", "dense", "hybrid"])
def test_ranked_responses_cannot_accept_even_integrity_checked_exact_marker(mode):
    wire = exact_wire()
    wire["evidence"][0]["retrieval_method"] = mode
    ordinary = response().model_dump()
    ordinary.update(mode=mode, status="OK", evidence=wire["evidence"])
    cls = RetrievalResponse
    if mode == "hybrid":
        cls = HybridRetrievalResponse
        ordinary["fusion"] = {"config": HybridConfig().model_dump()}
    with pytest.raises(ValidationError, match="cannot be interchanged"):
        cls.model_validate(ordinary)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("raw_score", 123.0),
        ("hash_check", "PAYLOAD_ONLY"),
        ("source_document_id", UUID(int=0)),
        ("node_id", None),
        ("content_sha256", "a" * 64),
        ("content_sha256", None),
        ("exact_binding", None),
    ],
)
def test_earliest_exact_evidence_invariant(key, value):
    data = exact_wire()["evidence"][0]
    data[key] = value
    with pytest.raises(ValidationError):
        UnifiedEvidence.model_validate(data)


def test_original_invalid_payload_and_invalid_exact_identity():
    wire = exact_wire()
    wire["evidence"][0].update(raw_score=123.0, hash_check="PAYLOAD_ONLY")
    with pytest.raises(ValidationError):
        RetrievalResponse.model_validate(dict(response().model_dump(), status="OK", evidence=wire["evidence"]))
    for key, value in [("selected_index_name", "bm25"), ("index", {}), ("exact_binding", None)]:
        wire = exact_wire()
        wire[key] = value
        with pytest.raises(ValidationError):
            ExactLookupResponse.model_validate(wire)
    wire = exact_wire()
    del wire["evidence"][0]["exact_binding"]["article"]
    with pytest.raises(ValidationError):
        ExactLookupResponse.model_validate(wire)


def test_normal_response_serialization_unchanged():
    for mode, score in [("bm25", "BM25"), ("dense", "COSINE_SIMILARITY")]:
        value = response(mode=mode, status="OK", evidence=(evidence(retrieval_method=mode, score_kind=score),))
        assert "exact_binding" not in value.model_dump()["evidence"][0]
        assert RetrievalResponse.model_validate_json(value.model_dump_json()) == value


SOURCE = dict(
    id=UUID(int=51),
    title="Văn bản thử",
    document_number="1/2025/QĐ-X",
    document_type="Quyết định",
    issuing_authority="Cơ quan",
)
STRUCTURE = UUID(int=52)
TARGET = ExactTarget(SOURCE["document_number"], "1", "1", None, "quyết định", None)


def fixture(*contents, limit=500, table=False, context=False):
    nodes = {
        "a": DocumentNodeWrite(node_id="a", kind="article", label="Điều 1: Thử"),
        "c": DocumentNodeWrite(node_id="c", kind="clause", label="Khoản 1", parent_node_id="a"),
    }
    blocks = []
    if context:
        blocks.append(DocumentBlockWrite(block_id="lead", node_id="a", content="Bao gồm:", ordinal=0))
    for text in contents:
        i = len(blocks)
        blocks.append(
            DocumentBlockWrite(
                block_id=f"b{i}",
                node_id="c",
                content=text,
                ordinal=i,
                start_offset=i * 100,
                end_offset=i * 100 + len(text),
                block_type="table" if table else "paragraph",
            )
        )
    chunks = []
    for i, row in enumerate(_make_chunks(blocks, nodes, SOURCE["title"], len, limit)):
        if row.node_id == "c":
            chunks.append(
                dict(
                    row.model_dump(),
                    id=UUID(int=i + 80),
                    source_document_id=SOURCE["id"],
                    document_structure_id=STRUCTURE,
                )
            )
    return [n.model_dump() for n in nodes.values()], [b.model_dump() for b in blocks], chunks


def select(values):
    nodes, blocks, chunks = values
    return select_provision(nodes, blocks, chunks, TARGET, 20, source=SOURCE, structure_id=STRUCTURE)[0]


def test_breadcrumb_multi_block_context():
    values = fixture("Một nội dung.", "Một điều kiện.", context=True)
    (chunk,) = select(values)
    assert chunk["metadata"]["context_block_ids"] == ["lead"]
    assert len(chunk["metadata"]["block_spans"]) == 2
    assert chunk["content"].endswith("Bao gồm:\n\nMột nội dung.\n\nMột điều kiện.")


def test_partial_spans_and_complete_multi_chunk_coverage():
    values = fixture("Một hai ba bốn năm sáu bảy tám chín mười." * 6, limit=115)
    chunks = select(values)
    assert len(chunks) > 1
    assert chunks[0]["metadata"]["block_spans"][0]["content_end"] < len(values[1][0]["content"])
    with pytest.raises(ExactLookupError, match="INCOMPLETE_EVIDENCE"):
        select((*values[:2], chunks[1:]))


def test_table_rows_reuse_parser_and_split_rows_fail_closed():
    table = "| Chủ thể | Điều kiện |\n|---|---|\n| A | đủ |\n| B | không đủ |"
    values = fixture(table, table=True)
    chunks = select(values)
    assert len(chunks) == 2 and chunks[1]["content"].endswith("Chủ thể: B; Điều kiện: không đủ")
    with pytest.raises(ExactLookupError, match="INCOMPLETE_EVIDENCE"):
        select((*values[:2], chunks[:1]))
    values = fixture(table.replace("không đủ", "không đủ " * 30), limit=130, table=True)
    with pytest.raises(ExactLookupError, match="REPRESENTATION_UNVERIFIED"):
        select(values)


@pytest.mark.parametrize(
    "mutation,reason",
    [
        ("self_hash_wrong_body", "BLOCK_CONTENT_MISMATCH"),
        ("unrelated_content", "BLOCK_CONTENT_MISMATCH"),
        ("foreign_source", "BLOCK_OWNERSHIP_MISMATCH"),
        ("foreign_block", "BLOCK_OWNERSHIP_MISMATCH"),
        ("span_outside", "INVALID_SPAN"),
        ("chunk_offset", "INVALID_SPAN"),
        ("missing_span", "INCOMPLETE_EVIDENCE"),
        ("mutation", "CONTENT_HASH_MISMATCH"),
        ("unsupported", "REPRESENTATION_UNVERIFIED"),
    ],
)
def test_block_binding_fail_closed(mutation, reason):
    values = fixture("Nội dung đúng.")
    row = values[2][0]
    span = row["metadata"]["block_spans"][0]
    if mutation in {"self_hash_wrong_body", "unrelated_content", "mutation"}:
        if mutation == "self_hash_wrong_body":
            row["content"] = row["content"].replace("đúng", "sai")
        elif mutation == "unrelated_content":
            row["content"] = "Văn bản thử > Điều 1: Thử > Khoản 1 > Văn bản hoàn toàn khác."
        else:
            row["content"] += "x"
        if mutation != "mutation":
            row["content_sha256"] = sha256(row["content"].encode()).hexdigest()
    elif mutation == "foreign_source":
        row["source_document_id"] = UUID(int=99)
    elif mutation == "foreign_block":
        span["block_id"] = "foreign"
    elif mutation == "span_outside":
        span["content_end"] = 1000
    elif mutation == "chunk_offset":
        row["end_offset"] += 1
    elif mutation == "missing_span":
        row["metadata"]["block_spans"] = []
    else:
        del row["metadata"]["context_block_ids"]
    with pytest.raises(ExactLookupError, match=reason):
        select(values)


def test_project_identity_only_compares_supported_endpoints():
    ref = "a" * 20
    other = "b" * 20
    rest = f"https://{ref}.supabase.co"
    check_exact_database_identity(
        rest, SecretStr(f"postgresql://postgres@db.{ref}.supabase.co/postgres?sslmode=require")
    )
    with pytest.raises(ValueError, match="^EXACT_LOOKUP_SUPABASE_PROJECT_MISMATCH$"):
        check_exact_database_identity(
            rest, SecretStr(f"postgresql://postgres.{other}@aws-0-region.pooler.supabase.com/postgres")
        )
    check_exact_database_identity(rest, SecretStr("host=db.example user=postgres"))
    check_exact_database_identity(rest, SecretStr(f"postgresql://postgres@db.{other}.supabase.co/postgres?host=other"))

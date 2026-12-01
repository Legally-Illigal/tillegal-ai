"""Decision policy/context tests with explicit synthetic premises, never live proof."""

from copy import deepcopy

import pytest

from src.applications.tillegal.agents.verify.context import ContextBuilder, check
from src.applications.tillegal.agents.verify.contracts import DIMENSIONS, SemanticAssessment, VerifyError, VerifyLimits
from src.applications.tillegal.agents.verify.decision import aggregate, combine_dimensions, content_supported, decide
from tests.unit.applications.tillegal.test_verify_native import bundle


def dims():
    d = {k: check("PASS", "SYNTHETIC_TEST_PREMISE_ONLY") for k in DIMENSIONS}
    d["applicability"] = check("NOT_APPLICABLE", "SOURCE_STATEMENT")
    return d


def semantic(label):
    return SemanticAssessment(label=label, explanation="Fixture only", quotes=())


@pytest.mark.parametrize(
    "change,label,kwargs,status",
    [
        ({}, "SUPPORTED", {}, "VERIFIED"),
        ({"temporal_validity": "UNKNOWN"}, "SUPPORTED", {}, "UNVERIFIED"),
        ({"evidence_completeness": "UNKNOWN"}, "SUPPORTED", {}, "UNVERIFIED"),
        ({"evidence_completeness": "FAIL"}, "SUPPORTED", {}, "INSUFFICIENT_EVIDENCE"),
        ({}, "PARTIALLY_SUPPORTED", {}, "INSUFFICIENT_EVIDENCE"),
        ({}, "INSUFFICIENT_CONTEXT", {}, "INSUFFICIENT_EVIDENCE"),
        ({}, "CONTRADICTED", {}, "INVALID"),
        ({"evidence_completeness": "UNKNOWN"}, "CONTRADICTED", {}, "UNVERIFIED"),
        ({}, "NOT_SUPPORTED", {}, "UNVERIFIED"),
        ({"execution": "ERROR"}, None, {}, "UNVERIFIED"),
        ({}, None, {"execution_error": True}, "UNVERIFIED"),
        ({}, None, {"source_unavailable": True}, "UNAVAILABLE"),
        ({"source_identity": "FAIL", "execution": "ERROR"}, None, {}, "INVALID"),
        ({"legal_version": "FAIL"}, "SUPPORTED", {}, "INVALID"),
        ({"applicability": "UNKNOWN"}, "SUPPORTED", {}, "UNVERIFIED"),
        ({"source_authority": "NOT_APPLICABLE"}, "SUPPORTED", {}, "UNVERIFIED"),
    ],
)
def test_decision_table(change, label, kwargs, status):
    d = dims()
    d.update({k: check(v) for k, v in change.items()})
    assert decide(d, semantic(label) if label else None, **kwargs) == status


def test_aggregation_preserves_wrong_and_redundancy():
    assert aggregate(["INVALID", "VERIFIED"]) == "INVALID"
    assert aggregate(["VERIFIED", "VERIFIED"]) == "VERIFIED"
    assert aggregate(["UNVERIFIED", "INSUFFICIENT_EVIDENCE"]) == "INSUFFICIENT_EVIDENCE"
    assert aggregate([]) is None
    assert content_supported(semantic("PARTIALLY_SUPPORTED")) is False
    assert content_supported(semantic("INSUFFICIENT_CONTEXT")) is None
    assert content_supported(semantic("SUPPORTED")) is True


def test_native_context_does_not_invent_legal_proof():
    s, _ = bundle()
    claim = s["claims"][0]
    before = deepcopy(s)
    contexts, pairs, errors = ContextBuilder().build(claim, s["citations"])
    assert s == before and not errors and contexts
    d = combine_dimensions(pairs)
    assert d["source_authority"].outcome == "UNKNOWN"
    assert d["evidence_completeness"].outcome == "UNKNOWN"
    assert d["temporal_validity"].outcome == "UNKNOWN"
    assert d["applicability"].outcome == "NOT_APPLICABLE"


def test_resolver_failure_keeps_cited_context():
    class Reader:
        def resolve(self, citations):
            raise TimeoutError()

    s, _ = bundle()
    contexts, pairs, errors = ContextBuilder(Reader()).build(s["claims"][0], s["citations"])
    assert contexts and errors[0]["code"] == "VERIFY_DATABASE_TIMEOUT"


def test_missing_database_record_is_not_missing_cached_content():
    class Reader:
        def resolve(self, citations):
            return {c["citation_id"]: {"state": "MISSING", "source": None} for c in citations}

    s, _ = bundle()
    contexts, pairs, errors = ContextBuilder(Reader()).build(s["claims"][0], s["citations"])
    assert contexts and not errors
    assert all(p["dimensions"]["source_identity"].outcome == "UNKNOWN" for p in pairs.values())


def test_context_limits_and_explicit_gap():
    s, _ = bundle()
    citation = deepcopy(s["citations"][0])
    citation["content"] = "x" * 300
    contexts, pairs, _ = ContextBuilder(limits=VerifyLimits(max_context_chars=128)).build(s["claims"][0], [citation])
    assert len(contexts[0].text) == 128 and contexts[0].truncated
    assert pairs[citation["citation_id"]]["dimensions"]["evidence_completeness"].outcome == "FAIL"
    # Excess citations are capped to the verify budget with a scan-cap diagnostic.
    contexts, _, errors = ContextBuilder().build(s["claims"][0], [citation] * 5)
    assert len(contexts) == 4 and any(e["code"] == "VERIFY_CITATION_SCAN_CAP" for e in errors)


@pytest.mark.parametrize("read_only", ["on", "off"])
def test_read_repository_enforces_transaction_before_data_and_rolls_back(monkeypatch, read_only):
    from pydantic import SecretStr

    from src.integrations.database.repositories import verify_read_repository as module

    statements = []

    class Cursor:
        def __init__(self, sql):
            self.sql = sql

        def fetchone(self):
            return {"transaction_read_only": read_only}

        def fetchall(self):
            return []

    class Connection:
        closed = False

        def execute(self, sql, params=None):
            statements.append(sql)
            return Cursor(sql)

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(module.psycopg, "connect", lambda *args, **kwargs: connection)
    s, _ = bundle()
    reader = module.VerifyReadRepository(SecretStr("not-a-real-dsn"))
    if read_only == "off":
        with pytest.raises(VerifyError):
            reader.resolve(s["citations"])
        assert not any("FROM public." in sql for sql in statements)
    else:
        rows = reader.resolve(s["citations"])
        assert rows["R1"]["state"] == "MISSING"
        assert statements.index("SHOW transaction_read_only") < next(
            i for i, x in enumerate(statements) if "FROM public." in x
        )
    assert statements[-1] == "ROLLBACK" and connection.closed and reader.audit[0]["rollback"]


def test_source_snapshot_mismatch_never_expands_other_snapshot():
    s, _ = bundle()
    citation = deepcopy(s["citations"][0])
    citation["source_metadata"]["source_snapshot_id"] = "old"

    class Reader:
        def resolve(self, citations):
            return {
                "R1": {
                    "state": "FOUND",
                    "source": {"id": citation["document_id"], "source_snapshot_id": "new"},
                    "chunk": {"document_structure_id": "new-structure", "node_id": "article-1"},
                    "blocks": [{"block_id": "new", "content": "Do not mix this new snapshot."}],
                }
            }

    contexts, _, errors = ContextBuilder(Reader()).build(s["claims"][0], [citation])
    assert errors[0]["code"] == "VERIFY_SNAPSHOT_CHANGED"
    assert len(contexts) == 1 and contexts[0].origin == "cited" and contexts[0].snapshot_id is None


def test_reconstruction_row_cap_is_known_omission_not_complete():
    s, _ = bundle()

    class Reader:
        def resolve(self, citations):
            return {
                "R1": {
                    "state": "FOUND",
                    "source": {"id": s["citations"][0]["document_id"]},
                    "chunk": {"document_structure_id": "parser-only", "node_id": "article-1"},
                    "blocks": [],
                    "node_cap_hit": True,
                }
            }

    contexts, pairs, _ = ContextBuilder(Reader()).build(s["claims"][0], s["citations"])
    assert pairs["R1"]["dimensions"]["evidence_completeness"].outcome == "FAIL"
    assert contexts[0].completeness.outcome == "FAIL"


def test_uncertain_original_attribution_cannot_be_erased_by_supported_joint():
    assert decide(dims(), semantic("SUPPORTED"), attribution_uncertain=True) == "UNVERIFIED"
    assert decide(dims(), semantic("SUPPORTED"), attribution_uncertain=False) == "VERIFIED"

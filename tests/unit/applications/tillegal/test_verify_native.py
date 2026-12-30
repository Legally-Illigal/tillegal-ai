"""Native Verify intake/canonicalization regressions; no network."""

import json
import unicodedata
from copy import deepcopy
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.verify.adapter import bind_native, restore_carrier
from src.applications.tillegal.agents.verify.binding import canonical_bytes, digest, strict_loads
from src.applications.tillegal.agents.verify.contracts import VerifyError
from tests.unit.applications.tillegal.test_summary_native import output, value


def bundle():
    v = value()
    return SummaryAgent(FixtureSummaryProvider(output(v))).summarize(v), restore_carrier(v["carrier"])


def test_bind_actual_renderer_snapshot_immutable():
    s, c = bundle()
    before = deepcopy(s)
    b = bind_native(s, c)
    s["claims"][0]["text"] = "changed"
    c.telemetry["new"] = True
    assert b.summary() == before
    b.summary()["claims"].clear()
    b.recheck()
    assert b.summary()["claims"]


@pytest.mark.parametrize(
    "field",
    [
        "content",
        "content_sha256",
        "title",
        "document_id",
        "evidence_id",
        "source_metadata",
        "chunk_metadata",
        "issued_on",
    ],
)
def test_copied_citation_tamper(field):
    s, c = bundle()
    s["citations"][0][field] = "tampered"
    with pytest.raises(VerifyError):
        bind_native(s, c)


@pytest.mark.parametrize(
    "kind",
    [
        "claim_id",
        "citation_id",
        "foreign_issue",
        "unused_citation",
        "display",
        "request",
        "date",
        "version",
        "extra",
        "carrier",
    ],
)
def test_native_references_renderer_tamper(kind):
    s, c = bundle()
    if kind == "claim_id":
        s["claims"][0]["claim_id"] = "foreign"
    if kind == "citation_id":
        s["citations"].append(deepcopy(s["citations"][0]))
    if kind == "foreign_issue":
        s["claims"][0]["issue_ids"] = ["foreign"]
    if kind == "unused_citation":
        x = deepcopy(s["citations"][0])
        x["citation_id"] = "R99"
        s["citations"].append(x)
    if kind == "display":
        s["display_response"] = "free tampered prose"
    if kind == "request":
        s["request_id"] = "foreign"
    if kind == "date":
        s["as_of_date"] = "2026-01-01"
    if kind == "version":
        s["draft_version"] = True
    if kind == "extra":
        s["proofs"] = {"PASS": True}
    if kind == "carrier":
        c.adapted.evidence_map.clear()
    with pytest.raises(VerifyError):
        bind_native(s, c)


def test_missing_carrier_and_legitimate_abstention_error():
    s, c = bundle()
    with pytest.raises(VerifyError):
        bind_native(s, None)
    v = value()
    abstain = SummaryAgent(
        FixtureSummaryProvider({"units": [], "limitations": ["No evidence"], "abstain": True})
    ).summarize(v)
    assert bind_native(abstain, restore_carrier(v["carrier"])).summary()["status"] == "ABSTAINED_UNVERIFIED"
    from src.applications.tillegal.agents.response.schemas import empty_result

    assert bind_native(empty_result({}, code="SUMMARY_ERROR"), None).summary()["status"] == "ERROR"


@pytest.mark.parametrize(
    "raw",
    [
        b'{"a":1,"a":2}',
        b'{"a":{"x":1,"x":2}}',
        b"NaN",
        b"1e999",
        b"Infinity",
        b"\xff",
        b'"\\ud800"',
        b"[" * 66 + b"0" + b"]" * 66,
    ],
)
def test_strict_bad_json(raw):
    with pytest.raises(VerifyError):
        strict_loads(raw)


def test_codec_vectors_and_domains():
    assert canonical_bytes(None) == b'["null"]'
    assert canonical_bytes({"b": 2, "a": 1}) == b'["object",[["a",["int","1"]],["b",["int","2"]]]]'
    assert digest({"a": 1, "b": 2}, "summary") == digest({"b": 2, "a": 1}, "summary")
    assert digest([1, 2], "summary") != digest([2, 1], "summary")
    assert digest(0.0, "summary") != digest(-0.0, "summary")
    assert digest(1, "summary") != digest(1.0, "summary")
    assert digest("Điều", "summary") != digest(unicodedata.normalize("NFD", "Điều"), "summary")
    assert digest("a\r\nb", "summary") != digest("a\nb", "summary")
    assert digest({}, "summary") != digest({}, "carrier")
    assert canonical_bytes(date(2026, 1, 1)) == b'["date","2026-01-01"]'
    assert canonical_bytes(UUID(int=1)) != canonical_bytes(str(UUID(int=1)))
    assert b"2026-01-01T00:00:00.000000Z" in canonical_bytes(datetime(2026, 1, 1, tzinfo=UTC))


@pytest.mark.parametrize("obj", [float("nan"), float("inf"), {1: "bad"}, set(), object(), datetime(2026, 1, 1)])
def test_reject_unsupported(obj):
    with pytest.raises(VerifyError):
        canonical_bytes(obj)


def test_size_and_detached_json():
    from src.applications.tillegal.agents.verify.binding import MAX_BYTES

    with pytest.raises(VerifyError):
        strict_loads('"' + "x" * (MAX_BYTES + 1) + '"')
    s, c = bundle()
    assert bind_native(json.dumps(s), c).summary() == s

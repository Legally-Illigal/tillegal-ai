"""Deterministic salvage of SUMMARY_CONTEXT_SCOPE_REQUIRED violations."""

from src.applications.tillegal.agents.response.schemas import salvage_scope_violations


def _native(content):
    return {"native": {"content": content, "document_binding": {"document_id": "D:1"}}}


def _unit(text, evidence_ids, issue_ids, statement_type="application"):
    return {
        "text": text,
        "evidence_ids": evidence_ids,
        "issue_ids": issue_ids,
        "statement_type": statement_type,
    }


def _input(native):
    return {"carrier": {"adapted": {"evidence_map": native}}}


def test_verbatim_unit_is_relabeled_not_dropped():
    parsed = {
        "abstain": False,
        "units": [_unit("Điều 4 quy định A", ["E:1"], ["I:1"])],
        "limitations": [],
    }
    summary_input = _input({"E:1": _native("Điều 4 quy định A")})
    violations = [{"rule": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "unit_index": 0}]

    repaired, stats = salvage_scope_violations(parsed, summary_input, violations)

    assert stats == {"relabeled_units": [0], "dropped_units": []}
    assert repaired["units"][0]["statement_type"] == "source_statement"
    assert repaired["abstain"] is False


def test_non_verbatim_unit_is_dropped_with_issue_limitation():
    parsed = {
        "abstain": False,
        "units": [_unit("Diễn giải tự do ngoài nguồn", ["E:1"], ["I:2"])],
        "limitations": ["giới hạn có sẵn"],
    }
    summary_input = _input({"E:1": _native("Nội dung nguồn khác hẳn")})
    violations = [{"rule": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "unit_index": 0}]

    repaired, stats = salvage_scope_violations(parsed, summary_input, violations)

    assert stats == {"relabeled_units": [], "dropped_units": [0]}
    assert repaired["units"] == []
    assert repaired["abstain"] is True
    assert repaired["limitations"] == [
        "giới hạn có sẵn",
        "I:2: bỏ khẳng định không đủ căn cứ phạm vi nguồn cho phần này",
    ]


def test_mixed_units_keep_survivors():
    verbatim = _unit("Trích nguyên văn", ["E:1"], ["I:1"])
    paraphrase = _unit("Phần diễn giải", ["E:1"], ["I:1"])
    clean = _unit("Unit hợp lệ", ["E:2"], ["I:3"], statement_type="source_statement")
    parsed = {"abstain": False, "units": [verbatim, paraphrase, clean], "limitations": []}
    summary_input = _input({"E:1": _native("Trích nguyên văn"), "E:2": _native("Nguồn khác")})
    violations = [
        {"rule": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "unit_index": 0},
        {"rule": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "unit_index": 1},
    ]

    repaired, stats = salvage_scope_violations(parsed, summary_input, violations)

    assert stats == {"relabeled_units": [0], "dropped_units": [1]}
    assert [u["text"] for u in repaired["units"]] == ["Trích nguyên văn", "Unit hợp lệ"]
    assert repaired["abstain"] is False


def test_mapping_mismatch_units_are_dropped():
    parsed = {
        "abstain": False,
        "units": [
            _unit("Ghép sai issue", ["E:1"], ["I:1"], statement_type="source_statement"),
            _unit("Unit hợp lệ", ["E:1"], ["I:1"], statement_type="source_statement"),
        ],
        "limitations": [],
    }
    summary_input = _input({"E:1": _native("Trích nguyên văn chung")})
    violations = [{"rule": "SUMMARY_ISSUE_EVIDENCE_MAPPING_MISMATCH", "unit_index": 0}]

    repaired, stats = salvage_scope_violations(parsed, summary_input, violations)

    assert stats == {"relabeled_units": [], "dropped_units": [0]}
    assert [u["text"] for u in repaired["units"]] == ["Unit hợp lệ"]
    assert repaired["abstain"] is False


def test_mixed_scope_and_mapping_violations_salvage_together():
    parsed = {
        "abstain": False,
        "units": [
            _unit("Trích nguyên văn", ["E:1"], ["I:1"]),
            _unit("Diễn giải sai issue", ["E:1"], ["I:2"]),
        ],
        "limitations": [],
    }
    summary_input = _input({"E:1": _native("Trích nguyên văn")})
    violations = [
        {"rule": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "unit_index": 0},
        {"rule": "SUMMARY_ISSUE_EVIDENCE_MAPPING_MISMATCH", "unit_index": 1},
    ]

    repaired, stats = salvage_scope_violations(parsed, summary_input, violations)

    assert stats == {"relabeled_units": [0], "dropped_units": [1]}
    assert repaired["units"][0]["statement_type"] == "source_statement"
    assert repaired["abstain"] is False


def test_invalid_reference_units_are_dropped():
    parsed = {
        "abstain": False,
        "units": [
            _unit("Trỏ evidence lạ", ["E:404"], ["I:1"], statement_type="source_statement"),
            _unit("Unit hợp lệ", ["E:1"], ["I:1"], statement_type="source_statement"),
        ],
        "limitations": [],
    }
    summary_input = _input({"E:1": _native("Nội dung nguồn")})
    violations = [{"rule": "SUMMARY_INVALID_OUTPUT_REFERENCE", "unit_index": 0}]

    repaired, stats = salvage_scope_violations(parsed, summary_input, violations)

    assert stats == {"relabeled_units": [], "dropped_units": [0]}
    assert [u["text"] for u in repaired["units"]] == ["Unit hợp lệ"]
    assert repaired["abstain"] is False


def test_duplicate_limitations_are_deduped():
    # Two dropped units on the same issue (plus a pre-existing identical
    # limitation) must not produce duplicate limitation strings — the output
    # schema requires them unique and the duplicate killed recovery proposals.
    parsed = {
        "abstain": False,
        "units": [
            _unit("Diễn giải 1", ["E:1"], ["I:1"]),
            _unit("Diễn giải 2", ["E:1"], ["I:1"]),
            _unit("Trích hợp lệ", ["E:1"], ["I:1"], statement_type="source_statement"),
        ],
        "limitations": ["I:1: bỏ khẳng định không đủ căn cứ phạm vi nguồn cho phần này"],
    }
    summary_input = _input({"E:1": _native("Trích nguyên văn chung")})
    violations = [
        {"rule": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "unit_index": 0},
        {"rule": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "unit_index": 1},
    ]

    repaired, stats = salvage_scope_violations(parsed, summary_input, violations)

    assert stats == {"relabeled_units": [], "dropped_units": [0, 1]}
    assert [u["text"] for u in repaired["units"]] == ["Trích hợp lệ"]
    assert len(repaired["limitations"]) == 1
    assert repaired["abstain"] is False


def test_unknown_rule_or_index_returns_none():
    scope = "SUMMARY_CONTEXT_SCOPE_REQUIRED"
    parsed = {"abstain": False, "units": [_unit("x", ["E:1"], ["I:1"])], "limitations": []}
    summary_input = _input({"E:1": _native("Nội dung")})
    assert salvage_scope_violations(parsed, summary_input, [{"rule": "OTHER_RULE", "unit_index": 0}]) is None
    assert salvage_scope_violations(parsed, summary_input, [{"rule": scope, "unit_index": 9}]) is None
    assert salvage_scope_violations(parsed, summary_input, []) is None
    assert salvage_scope_violations({"units": "not-a-list"}, summary_input, [{"rule": scope, "unit_index": 0}]) is None

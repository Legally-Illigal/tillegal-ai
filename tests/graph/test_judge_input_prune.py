"""Projection pruning: oversized judge inputs shrink to cited+fresh evidence."""

from copy import deepcopy
from dataclasses import asdict

import pytest

from examples.evidence_multiround_offline import REQUEST_ID, fixture_rounds
from src.applications.tillegal.agents.evidence.accumulator import (
    AccumulationError,
    AccumulationLimits,
    accumulate_rounds,
)
from src.applications.tillegal.agents.judge.multiround import adapt_rounds, judge_input_keep_ids
from src.applications.tillegal.agents.judge.support import canonical_json


def _archive():
    plan, options, rounds = fixture_rounds()
    return accumulate_rounds(rounds, request_id=REQUEST_ID, canonical_plan=plan, options=options)


def test_adapt_rounds_prunes_uncited_evidence_to_fit_limit():
    archive = _archive()
    full = adapt_rounds(archive)
    all_ids = sorted(e["evidence_id"] for e in full.judge_input["evidence"])
    keep = {all_ids[0]}

    # Size the limit exactly at the pruned projection: full input exceeds it,
    # the pruned one must pass.
    from copy import deepcopy

    from src.applications.tillegal.agents.judge.multiround import _prune_projection

    probe = deepcopy(full.judge_input)
    _prune_projection(probe, keep)
    limit = len(canonical_json(probe))
    assert limit < len(canonical_json(full.judge_input))

    adapted = adapt_rounds(archive, limits=AccumulationLimits(max_judge_input_bytes=limit), keep_evidence_ids=keep)
    stats = adapted.native_context["prune"]
    assert stats["pruned_evidence_count"] == len(all_ids) - 1
    assert stats["kept_evidence_count"] == 1
    assert {e["evidence_id"] for e in adapted.judge_input["evidence"]} == keep
    # Citation metadata stays complete even though content was pruned.
    assert set(adapted.evidence_map) == set(all_ids)


def test_adapt_rounds_without_keep_set_still_raises():
    archive = _archive()
    full = adapt_rounds(archive)
    full_bytes = len(canonical_json(full.judge_input))
    with pytest.raises(AccumulationError) as excinfo:
        adapt_rounds(archive, limits=AccumulationLimits(max_judge_input_bytes=full_bytes - 1))
    assert excinfo.value.code == "MULTI_ROUND_JUDGE_INPUT_LIMIT"


def test_judge_input_keep_ids_cited_plus_fresh():
    archive = _archive()
    full = adapt_rounds(archive)
    ids = sorted(e["evidence_id"] for e in full.judge_input["evidence"])
    previous = {
        "judge_result": {"issue_checks": [{"evidence_ids": [ids[0]]}]},
        "adapted": {"judge_input": {"search_rounds_completed": 1}},
    }
    keep = judge_input_keep_ids(previous, archive)
    assert ids[0] in keep
    # Evidence first seen in a round the previous assessment never covered is fresh.
    stale_only = [
        eid
        for eid, entry in archive.evidence_store.items()
        if all(o.round_index < 1 for o in entry.occurrences) and eid != ids[0]
    ]
    for eid in stale_only:
        assert eid not in keep


def test_judge_input_keep_ids_none_on_unusable_previous():
    archive = _archive()
    assert judge_input_keep_ids(None, archive) is None
    assert judge_input_keep_ids({"judge_result": {}}, archive) is None


def test_packing_mode_defers_byte_check_for_carrier_replay(monkeypatch):
    """Regression: restoring a pruned carrier rebuilds the FULL projection first;
    when that rebuild exceeds the default byte limit the restore must still work
    (adapter replays with for_packing=True, then re-prunes)."""
    from src.applications.tillegal.agents.evidence.accumulator import (
        AccumulationLimits as DefaultAccumulationLimits,
    )
    from src.applications.tillegal.agents.judge import multiround as mr

    archive = _archive()
    assert len(canonical_json(adapt_rounds(archive).judge_input)) > 1024

    real = DefaultAccumulationLimits()

    def tiny_limits(*args, **kwargs):
        return DefaultAccumulationLimits(
            max_archive_bytes=real.max_archive_bytes,
            max_rounds=real.max_rounds,
            max_evidence=real.max_evidence,
            max_occurrences=real.max_occurrences,
            max_judge_input_bytes=1024,
        )

    monkeypatch.setattr(mr, "AccumulationLimits", tiny_limits)
    with pytest.raises(AccumulationError):
        adapt_rounds(archive)
    # The replay path: byte check deferred, prune re-applied afterwards.
    rebuilt = adapt_rounds(archive, for_packing=True)
    assert rebuilt.judge_input["evidence"]  # full projection available for re-pruning


def test_pruned_projection_replays_deterministically():
    """The restore branch (adapter.py multi-round-v1) rebuilds full then re-prunes;
    the replay must byte-match the original pruned carrier."""
    from src.applications.tillegal.agents.judge.multiround import _prune_projection

    archive = _archive()
    full = adapt_rounds(archive)
    ids = sorted(e["evidence_id"] for e in full.judge_input["evidence"])
    keep = {ids[0]}
    probe = deepcopy(full.judge_input)
    _prune_projection(probe, keep)
    limit = len(canonical_json(probe))

    pruned = adapt_rounds(archive, limits=AccumulationLimits(max_judge_input_bytes=limit), keep_evidence_ids=keep)
    rebuilt = adapt_rounds(archive)
    _prune_projection(rebuilt.judge_input, keep)
    rebuilt.native_context["prune"] = pruned.native_context["prune"]
    assert canonical_json(asdict(rebuilt)) == canonical_json(asdict(pruned))

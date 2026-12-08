"""Replay exactly the saved real run when locally available; no replacement data."""

import asyncio
from pathlib import Path

import pytest

from scripts.replay_judge_context_pack import OFFLINE_METHOD, offline_estimate, replay_run

RUN = Path(
    "D:/Trang/TilLegal (Legal AI)/tillegal-ai-evidence-guards/tmp/summary-judge-online/"
    "multi-2e379d66226142828ed63600a5d6e47a"
)


@pytest.mark.skipif(not RUN.exists(), reason="Real saved baseline artifacts not present; never synthesize substitute")
def test_real_two_round_baseline_and_honest_measurement_labels():
    report, carriers = asyncio.run(replay_run(RUN, counter=offline_estimate, count_method=OFFLINE_METHOD))
    rows = report["rounds"]
    assert len(rows) == len(carriers) == 2
    assert [r["baseline_input_tokens_historical_provider"] for r in rows] == [15805, 26953]
    assert rows[1]["archive_evidence"] == 30
    for row in rows:
        assert row["packed_prompt_bytes"] < row["baseline_prompt_bytes"]
        assert row["packed_input_count_offline"] <= 16000 - 512
        assert row["archive_hash_unchanged"] and row["source_hashes_unchanged"]
        assert row["selected"] + row["omitted"] == row["archive_evidence"]
        assert row["count_method"] == OFFLINE_METHOD
        assert "not proof" in row["measurement_notice"]
    assert rows[1]["old_output_replay"] == "OLD_ERROR_ONLY_NO_VERDICT"


def test_missing_artifacts_fail_instead_of_replacing_with_fixture(tmp_path):
    with pytest.raises(ValueError, match="REPLAY_NO_JUDGE_CARRIER_EVENTS"):
        asyncio.run(replay_run(tmp_path, counter=offline_estimate, count_method=OFFLINE_METHOD))

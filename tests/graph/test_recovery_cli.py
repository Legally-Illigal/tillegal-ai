"""CLI recovery opt-in, artifact history and legacy mode tests."""

import json

import pytest

from scripts.run_multiround import main


def test_repair_requires_verify_before_any_io(tmp_path):
    with pytest.raises(SystemExit) as error:
        main(["--repair-mode", "--output-root", str(tmp_path)])
    assert error.value.code == 2 and not list(tmp_path.iterdir())


def test_fixture_cli_records_version_history(tmp_path, capsys):
    code = main(["--with-verify", "--repair-mode", "--output-root", str(tmp_path)])
    assert code == 0
    folder = next(tmp_path.iterdir())
    result = json.loads((folder / "output.json").read_text(encoding="utf-8"))
    assert result["schema_version"] == "recovery-workflow-v1" and result["draft_version"] == 2
    first = json.loads((folder / "recovery/01/summary.json").read_text(encoding="utf-8"))
    second = json.loads((folder / "recovery/02/summary.json").read_text(encoding="utf-8"))
    assert first["draft_version"] == 1 and second["draft_version"] == 2
    assert (folder / "verify/report.json").is_file()
    assert "Khắc phục có giới hạn" in capsys.readouterr().out


def test_legacy_cli_never_enables_repair_implicitly(tmp_path, capsys):
    code = main(["--with-verify", "--output-root", str(tmp_path)])
    assert code == 0
    result = json.loads(next(tmp_path.glob("*/output.json")).read_text(encoding="utf-8"))
    assert result["schema_version"] == "verified-workflow-v1" and result["recovery_info"] is None
    assert result["trace"].count("verify") == 1


@pytest.mark.parametrize(
    "scenario", ["revision", "evidence", "retry", "no_action", "source_candidate", "source_unresolved"]
)
def test_named_examples_use_real_graph_and_bounded_calls(scenario):
    import asyncio

    from examples.orchestrator_recovery_offline import main as example

    output = asyncio.run(example(scenario))
    assert output.schema_version == "recovery-workflow-v1"
    assert output.counters.search_rounds_completed <= 3
    assert output.recovery_info["counters"]["revision_attempts"] <= 1
    assert output.recovery_info["counters"]["verify_retries"] <= 1
    if scenario == "source_candidate":
        assert output.recovery_info["stop_reason"] == "SOURCE_CANDIDATE_NOT_VERIFIED"
    if scenario == "source_unresolved":
        assert output.recovery_info["stop_reason"] == "SOURCE_IDENTITY_LOCATION_UNKNOWN"

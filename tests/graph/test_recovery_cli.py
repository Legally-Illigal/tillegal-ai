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
    assert result["schema_version"] == "recovery-workflow-v2" and result["draft_version"] == 2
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


@pytest.mark.parametrize("scenario", ["revision", "evidence", "retry", "no_action", "source_unavailable"])
def test_named_examples_use_real_graph_and_bounded_calls(scenario):
    import asyncio

    from examples.orchestrator_recovery_offline import main as example

    output = asyncio.run(example(scenario))
    assert output.schema_version == "recovery-workflow-v2"
    assert output.counters.search_rounds_completed <= 3
    assert output.recovery_info["counters"]["revision_attempts"] <= 1
    assert output.recovery_info["counters"]["verify_retries"] <= 1
    if scenario == "source_unavailable":
        assert output.recovery_info["stop_reason"] == "SOURCE_UNAVAILABLE_NO_REPLACEMENT"
        assert output.counters.search_rounds_completed == 1
        assert output.recovery_info["counters"]["post_search_attempts"] == 0


def test_removed_source_option_rejected_before_io(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        main(["--with-verify", "--repair-mode", "--max-source-repairs", "1", "--output-root", str(tmp_path)])
    assert error.value.code == 2
    assert "unrecognized arguments: --max-source-repairs" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_unavailable_source_cli_preserves_bound_draft_and_displays_limit(tmp_path, capsys, monkeypatch):
    import examples.orchestrator_recovery_offline as fixture_module
    from examples.orchestrator_recovery_offline import scenario_workflow

    # CLI fixture dependency injection, retaining the actual graph and artifact writer.
    fixture = scenario_workflow("source_unavailable")
    monkeypatch.setattr(fixture_module, "fixture_recovery_workflow", lambda **kwargs: fixture)
    code = main(["--with-verify", "--repair-mode", "--output-root", str(tmp_path)])
    assert code == 1
    result = json.loads(next(tmp_path.glob("*/output.json")).read_text(encoding="utf-8"))
    assert result["schema_version"] == "recovery-workflow-v2"
    assert result["recovery_info"]["stop_reason"] == "SOURCE_UNAVAILABLE_NO_REPLACEMENT"
    assert result["summary_output"] == result["recovery_info"]["history"][0]["summary"]
    assert result["counters"]["search_rounds_completed"] == 1
    assert "SOURCE_UNAVAILABLE_NO_REPLACEMENT" in result["limitations"]
    assert "Không truy cập được nguồn" in capsys.readouterr().out
    assert "không tìm nguồn thay thế" in next(tmp_path.glob("*/display.txt")).read_text(encoding="utf-8")

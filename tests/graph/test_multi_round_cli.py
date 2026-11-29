"""Fixture CLI, artifacts, live gates and owner-loop construction, without live I/O."""

import asyncio
import json

import pytest

from scripts import run_multiround as cli


def test_fixture_cli_does_not_load_live_configuration(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "build_live", lambda *args: pytest.fail("live configuration must not be loaded"))
    assert cli.main(["--output-root", str(tmp_path)]) == 0
    folder = next(tmp_path.iterdir())
    output = json.loads((folder / "output.json").read_text(encoding="utf-8"))
    assert output["counters"]["search_rounds_completed"] == 2
    assert output["verification_status"] == "NOT_RUN"
    files = list(folder.glob("*-judge-started.json"))
    assert len(files) == 2
    events = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    assert {e["round_id"] for e in events} == {"round-1", "round-2"}
    assert len({e["attempt_id"] for e in events}) == 2
    assert (folder / "display.txt").read_text(encoding="utf-8").strip()
    assert "judge_sufficient" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv", [["--allow-live"], ["--question", "custom"], ["--timeout-seconds", "nan"], ["--timeout-seconds", "0"]]
)
def test_cli_invalid_args_never_build_workflow(argv, monkeypatch):
    monkeypatch.setattr(cli, "build_live", lambda *args: pytest.fail("must not build live workflow"))
    with pytest.raises(SystemExit):
        cli.main(argv)


def test_invalid_budget_has_safe_failure_without_artifacts(tmp_path, capsys):
    assert cli.main(["--max-search-rounds", "0", "--output-root", str(tmp_path)]) == 1
    assert not list(tmp_path.iterdir())
    assert "QA_RUN_FAILED" in capsys.readouterr().err


def test_live_execution_keeps_builder_on_async_owner_loop(tmp_path, monkeypatch):
    from examples.orchestrator_multiround_offline import fixture_workflow

    loops = []
    workflow, question, *_ = fixture_workflow()

    def build(args, config, sink):
        loops.append(asyncio.get_running_loop())
        return workflow

    monkeypatch.setattr(cli, "build_live", build)
    assert (
        cli.main(["--allow-live", "--question", question, "--as-of-date", "2026-11-29", "--output-root", str(tmp_path)])
        == 0
    )
    assert len(loops) == 1

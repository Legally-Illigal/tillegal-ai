"""Offline check of web profile and launch boundary; no server or model calls."""

from unittest.mock import Mock

import pytest

from scripts import run_web_local


def test_local_web_entrypoint_loads_env_and_preserves_be_token(monkeypatch):
    import uvicorn

    monkeypatch.setattr(run_web_local, "load_dotenv", Mock())
    monkeypatch.setattr(run_web_local.os, "environ", {"AI_SERVICE_TOKEN": "fixture-token"})
    launch = Mock()
    monkeypatch.setattr(uvicorn, "run", launch)
    run_web_local.main()
    assert run_web_local.os.environ["AI_SERVICE_TOKEN"] == "fixture-token"
    assert run_web_local.os.environ["ORCHESTRATOR_SINGLE_AGENT_FULL_ENABLED"] == "true"
    assert run_web_local.os.environ["SUPABASE_AUTO_MIGRATE"] == "false"
    assert run_web_local.os.environ["VBPL_API_WORKER_ENABLED"] == "false"
    assert run_web_local.os.environ["ORCHESTRATOR_JUDGE_INPUT_TOKEN_LIMIT"] == "15000"
    assert "ORCHESTRATOR_MAX_JUDGE_RETRIES" not in run_web_local.os.environ
    launch.assert_called_once_with("src.main:app", host="127.0.0.1", port=8000, log_level="info")


def test_missing_service_token_does_not_launch_server(monkeypatch):
    import uvicorn

    monkeypatch.setattr(run_web_local, "load_dotenv", Mock())
    monkeypatch.setattr(run_web_local.os, "environ", {})
    launch = Mock()
    monkeypatch.setattr(uvicorn, "run", launch)
    with pytest.raises(SystemExit, match="AI_SERVICE_TOKEN"):
        run_web_local.main()
    launch.assert_not_called()

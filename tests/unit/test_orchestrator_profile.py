"""Configuration precedence and runtime authorization, entirely offline."""

import asyncio
from datetime import date

import pytest
from pydantic import ValidationError

from scripts.run_multiround import parser
from src.applications.tillegal.runtime_profile import (
    build_live_workflow,
    cli_profile,
    graph_config,
    profile_for_mode,
    recovery_config,
)
from src.core.config import AppSettings, OrchestratorSettings, load_settings


def test_defaults_and_shared_modes():
    p = OrchestratorSettings()
    assert (p.retrieval_mode, p.top_k, p.max_search_rounds, p.timeout_seconds) == ("bm25", 5, 5, 240)
    assert p.verify_enabled and p.expand_verify_context and p.repair_enabled
    assert not p.check_temporal
    assert not p.live_enabled
    # Regular users (single_agent) take the fast lean pipeline; lawyers (multi_agent) keep full.
    lean = profile_for_mode(p, "single_agent")
    assert lean.profile == "lean" and not lean.verify_enabled and not lean.repair_enabled
    assert lean.max_search_rounds == 1
    full = profile_for_mode(p, "multi_agent")
    assert full == p and full.max_search_rounds == 5 and full.verify_enabled
    with pytest.raises(ValueError):
        profile_for_mode(p, "invented")


def test_yaml_env_cli_precedence(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text("orchestrator:\n  top_k: 7\n  timeout_seconds: 300\n", encoding="utf-8")
    assert load_settings(path, environ={}).orchestrator.top_k == 7
    settings = load_settings(path, environ={"ORCHESTRATOR_TOP_K": "8", "ORCHESTRATOR_MAX_SEARCH_ROUNDS": "2"})
    assert settings.orchestrator.top_k == 8
    base = cli_profile(settings, parser().parse_args([]))
    assert base.top_k == 8 and base.timeout_seconds == 300 and base.max_search_rounds == 2
    assert not base.verify_enabled and not base.repair_enabled and not base.check_temporal
    overridden = cli_profile(settings, parser().parse_args(["--top-k", "5", "--full-profile"]))
    assert overridden.top_k == 5 and overridden.verify_enabled
    full = cli_profile(settings, parser().parse_args(["--full-profile"]))
    assert full == settings.orchestrator
    assert graph_config(full).max_search_rounds == 2
    assert recovery_config(full).max_post_verify_searches == 2


@pytest.mark.parametrize(
    "key,value",
    [
        ("TOP_K", "0"),
        ("TOP_K", "51"),
        ("TOP_K", "1.5"),
        ("TIMEOUT_SECONDS", "nan"),
        ("TIMEOUT_SECONDS", "inf"),
        ("TIMEOUT_SECONDS", "0"),
        ("MAX_SEARCH_ROUNDS", "17"),
        ("MAX_VERIFY_RETRIES", "-1"),
        ("VERIFY_ENABLED", "yes"),
        ("LIVE_ENABLED", "sometimes"),
        ("MAX_INFLIGHT", "0"),
        ("RETRIEVAL_MODE", "dense"),
    ],
)
def test_bad_environment_rejected(tmp_path, key, value):
    path = tmp_path / "app.yaml"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        load_settings(path, environ={"ORCHESTRATOR_" + key: value})


@pytest.mark.parametrize(
    "values", [{"verify_enabled": False}, {"top_k": True}, {"timeout_seconds": True}, {"check_temporal": "true"}]
)
def test_typed_validation(values):
    with pytest.raises(ValidationError):
        OrchestratorSettings(**values)


def test_offline_loader_never_reads_dotenv(monkeypatch):
    monkeypatch.setattr("src.core.config.load_dotenv", lambda **kw: pytest.fail("dotenv read"))
    assert load_settings(environ={}).orchestrator.top_k == 5


def test_factory_requires_explicit_live_before_any_io(tmp_path):
    with pytest.raises(ValueError, match="OPT_IN"):
        build_live_workflow(
            OrchestratorSettings(live_enabled=True),
            settings=AppSettings(),
            as_of_date=date(2026, 11, 30),
            run_folder=tmp_path,
        )
    assert not list(tmp_path.iterdir())


def test_factory_owner_loop_and_budget_path(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import src.applications.tillegal.agents.query.gemini as gemini
    import src.multi_round_bootstrap as bootstrap
    import src.query_search_bootstrap as query_bootstrap

    captures = []

    async def completion(**kwargs):
        raise AssertionError("no provider calls")

    query = SimpleNamespace(model="gemini-3.5-flash-lite", timeout_seconds=30, complete=completion)
    monkeypatch.setattr(gemini, "create_gemini_query_agent", lambda **kw: query)

    def pipeline(settings, options, **kwargs):
        captures.append(options)
        return SimpleNamespace(query_agent=query)

    monkeypatch.setattr(query_bootstrap, "create_query_search", pipeline)
    monkeypatch.setattr(bootstrap, "create_multi_round_workflow", lambda pipeline, **kwargs: kwargs)

    async def execute():
        loop = asyncio.get_running_loop()
        p = OrchestratorSettings()
        result = build_live_workflow(
            p,
            settings=AppSettings(),
            as_of_date=date(2026, 11, 30),
            run_folder=tmp_path,
            allow_live=True,
            environ={
                "GOOGLE_API_KEY": "fixture-key",
                "SUPABASE_URL": "fixture-url",
                "SUPABASE_SERVICE_ROLE_KEY": "fixture-key",
            },
        )
        assert result["judge_provider"].loop is loop
        assert result["verify_agent"].verifier.loop is loop
        assert result["judge_provider"].complete.timeout_seconds == 90
        assert result["judge_provider"].timeout_seconds > result["judge_provider"].complete.timeout_seconds
        assert result["judge_provider"].complete.transient_retries == 2
        judge_pacer = result["judge_provider"].complete.generation_pacer
        assert judge_pacer is not None and judge_pacer is result["summary_provider"].complete.generation_pacer
        assert result["verify_agent"].verifier.timeout_seconds == 60
        assert result["recovery_config"].max_post_verify_searches == 2

    asyncio.run(execute())
    assert captures[0].top_k == 5


def test_search_phase_budgets_environment_and_cli(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text("{}", encoding="utf-8")
    settings = load_settings(path, environ={"ORCHESTRATOR_MAX_JUDGE_SEARCHES": "1"})
    assert settings.orchestrator.max_judge_searches == 1
    profile = cli_profile(
        settings,
        parser().parse_args(
            [
                "--full-profile",
                "--max-search-rounds",
                "5",
                "--max-judge-searches",
                "2",
                "--max-post-verify-searches",
                "2",
            ]
        ),
    )
    assert graph_config(profile).max_judge_searches == 2
    assert graph_config(profile).max_search_rounds == 5
    assert recovery_config(profile).max_post_verify_searches == 2


def test_temporal_optional_default_off_and_explicit_optin(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text("{}", encoding="utf-8")
    settings = load_settings(path, environ={})
    assert not settings.orchestrator.check_temporal
    assert not cli_profile(settings, parser().parse_args(["--full-profile"])).check_temporal
    assert cli_profile(settings, parser().parse_args(["--with-verify", "--check-temporal"])).check_temporal
    assert load_settings(path, environ={"ORCHESTRATOR_CHECK_TEMPORAL": "true"}).orchestrator.check_temporal


def test_server_can_opt_in_to_full_workflow_for_regular_users():
    settings = load_settings(environ={"ORCHESTRATOR_SINGLE_AGENT_FULL_ENABLED": "true"})
    profile = profile_for_mode(settings.orchestrator, "single_agent")
    assert profile == settings.orchestrator
    assert profile.max_search_rounds > 1
    assert profile.verify_enabled
    with pytest.raises(ValueError):
        profile_for_mode(settings.orchestrator, "invented")

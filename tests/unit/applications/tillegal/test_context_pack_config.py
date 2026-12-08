"""Explicit opt-in and unchanged defaults/search filters; no environment secrets."""

from scripts.run_multiround import parser
from src.applications.tillegal.runtime_profile import cli_profile, graph_config
from src.core.config import load_settings


def test_environment_optin_packing_does_not_override_search_or_token_budget(tmp_path):
    path = tmp_path / "app.yaml"
    path.write_text("{}", encoding="utf-8")
    legacy = load_settings(path, environ={})
    assert not legacy.orchestrator.judge_context_pack_enabled
    assert legacy.orchestrator.judge_input_token_limit == 15000
    configured = load_settings(
        path,
        environ={
            "ORCHESTRATOR_JUDGE_CONTEXT_PACK_ENABLED": "true",
            "ORCHESTRATOR_JUDGE_INPUT_TOKEN_LIMIT": "16000",
            "ORCHESTRATOR_JUDGE_PACK_RESERVE_TOKENS": "512",
            "ORCHESTRATOR_JUDGE_PACK_MAX_COUNTS": "12",
        },
    )
    profile = cli_profile(
        configured,
        parser().parse_args(
            [
                "--top-k",
                "10",
                "--max-search-rounds",
                "3",
                "--max-judge-searches",
                "2",
            ]
        ),
    )
    assert graph_config(profile).judge_context_pack_enabled
    assert profile.top_k == 10 and profile.max_search_rounds == 3 and profile.max_judge_searches == 2
    assert profile.judge_input_token_limit == 16000 and profile.judge_pack_reserve_tokens == 512

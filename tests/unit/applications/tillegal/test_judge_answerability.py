"""Prompt wiring regressions; these fixtures do not measure model accuracy."""

from copy import deepcopy

from src.applications.tillegal.agents.judge.adapter import adapt_search
from src.applications.tillegal.agents.judge.agent import JudgeAgent, judge_messages
from src.applications.tillegal.agents.judge.prompts import ANSWERABILITY_PROMPT_VERSION, PROMPT_VERSION
from tests.unit.applications.tillegal.test_judge_native import args, response, state


def test_direct_judge_receives_answerability_policy_and_preserves_contract():
    adapted = adapt_search(state(), **args())
    output = response(adapted, status="INSUFFICIENT")
    calls = []

    class Provider:
        mode = "mock"
        model = "fixture"

        def generate(self, messages):
            import json

            calls.append(deepcopy(messages))
            return json.dumps(output)

    telemetry = {}
    actual = JudgeAgent(Provider()).evaluate(adapted.judge_input, telemetry=telemetry)
    assert actual == output
    assert telemetry["prompt_version"] == ANSWERABILITY_PROMPT_VERSION
    system = calls[0][0]["content"]
    assert "ĐÁNH GIÁ ĐÚNG YÊU CẦU" in system
    assert "phương pháp thẩm định" in system
    assert "điều kiện cần thành điều kiện đủ" in system
    assert "Điều 58" not in system and "Điều 20" not in system
    assert calls[0][1] == judge_messages(adapted.judge_input)[1]


def test_historical_request_codec_stays_unchanged_for_binding():
    adapted = adapt_search(state(), **args())
    system = judge_messages(adapted.judge_input)[0]["content"]
    assert "PROMPT_VERSION=" + PROMPT_VERSION in system
    assert "ĐÁNH GIÁ ĐÚNG YÊU CẦU" not in system

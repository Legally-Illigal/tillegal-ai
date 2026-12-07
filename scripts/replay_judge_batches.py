"""Offline transport replay: all saved sources, fake counter and nonsemantic verdicts.

No key, network, new retrieval, or claims about legal answer quality.
"""

import argparse
import asyncio
import json
from pathlib import Path

from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingConfig, request_for
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.judge.related_batches import assess_batches
from src.applications.tillegal.agents.judge.support import canonical_json

PROFILE = {"model": "gemini-3.5-flash-lite", "max_output_tokens": 4096}


class NonsemanticProvider:
    mode = "mock"
    model = PROFILE["model"]

    def prepare_request(self, messages):
        return request_for(messages, PROFILE)

    def generate_prepared(self, request):
        value = json.loads(request["contents"][0]["parts"][0]["text"])
        verdict = {
            "status": "INSUFFICIENT",
            "issue_checks": [
                {"issue_id": i["issue_id"], "coverage": "none", "evidence_ids": []}
                for i in value["query_plan"]["issues"]
            ],
            "usable_evidence_ids": [],
            "missing_items": ["Replay fixture does not evaluate semantics."],
            "next_queries": [],
            "explanation": "Nonsemantic transport replay only.",
            "error_code": None,
        }
        schema = request["generationConfig"]["responseJsonSchema"]["properties"]
        if "verdict" in schema:
            if "resolutions" in schema:
                return json.dumps(
                    {
                        "verdict": verdict,
                        "resolutions": [
                            {"check_id": c["check_id"], "status": "UNRESOLVED", "reason": "Nonsemantic fixture"}
                            for c in value["cross_checks"]
                        ],
                    }
                )
            return json.dumps({"verdict": verdict, "cross_checks": []})
        return json.dumps(verdict)


async def replay(path):
    output = json.loads((path / "output.json").read_text(encoding="utf-8"))
    archive = output["evidence_archive"]
    rows = []
    for index in range(len(archive["search_rounds"])):
        from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds

        current = accumulate_rounds(
            archive["search_rounds"][: index + 1],
            request_id=archive["request_id"],
            canonical_plan=archive["canonical_plan"],
            options=archive["options"],
        )
        base = adapt_rounds(current, for_packing=True)

        async def count(request, *, model):
            return max(1, (len(canonical_json(request)) + 2) // 3)

        async def emit(phase, **fields):
            pass

        packer = ContextPacker(
            count, profile=PROFILE, config=PackingConfig(), count_method="OFFLINE_BYTE_DIV_3_ESTIMATE"
        )
        carrier = await assess_batches(base, JudgeAgent(NonsemanticProvider()), packer, emit)
        from dataclasses import asdict

        restore_judge_carrier(asdict(carrier))
        m = carrier.adapted.native_context["manifest"]
        rows.append(
            {
                "round": index + 1,
                "archive_evidence": len(base.evidence_map),
                "batch_count": len(m["batches"]),
                "covered": len({eid for b in m["batches"] for eid in b["evidence_ids"]}),
                "source_appearances": sum(len(b["evidence_ids"]) for b in m["batches"]),
                "known_relations": len(m.get("relations", [])),
                "cross_requests": len(m.get("cross_records", [])),
                "batch_input_estimates": [b["input_tokens"] for b in m["batches"]],
                "synthesis_input_estimate": m["synthesis"]["input_tokens"],
                "count_calls": m["count_calls"],
                "generation_calls_fixture": carrier.telemetry["provider_calls"],
                "offline_carrier_restore": "PASS",
            }
        )
    return {
        "measurement": "OFFLINE_BYTE_DIV_3_ESTIMATE_NOT_GEMINI_TOKEN_COUNT",
        "semantics": "NOT_EVALUATED",
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = asyncio.run(replay(args.run))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()

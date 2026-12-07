"""Offline replay of saved Judge carriers. Never loads .env or invokes an API.

CLI uses a deliberately labelled heuristic. Python replay_run accepts an injected
async counter(request, model=...) so tests can use deterministic fake counters.
Historical provider measurements are reported separately, never used to calibrate
or claim exact Gemini-token savings for a new request.
"""

import argparse
import asyncio
import json
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import build_judge_messages, judge_messages
from src.applications.tillegal.agents.judge.context_pack import (
    ContextPacker,
    PackingConfig,
    PackingError,
    digest,
    request_for,
)
from src.applications.tillegal.agents.judge.schemas import JudgeError, error_result, validate_output
from src.applications.tillegal.agents.judge.support import canonical_json

OFFLINE_METHOD = "offline-estimate:utf8-request-bytes-div3;not-Gemini-tokenizer"


async def offline_estimate(request, *, model):
    """Explicit heuristic only, not an exact tokenizer or Gemini quota check."""
    return max(1, (len(canonical_json(request)) + 2) // 3)


async def replay_run(run_folder, *, counter, count_method, config=None):
    folder = Path(run_folder)
    files = sorted(folder.glob("*-judge-finished.json"))
    if not files:
        raise ValueError("REPLAY_NO_JUDGE_CARRIER_EVENTS")
    ledger_path = folder / "generation-budget.json"
    ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else []
    rows, carriers = [], []
    for path in files:
        event = json.loads(path.read_text(encoding="utf-8"))
        raw = event["output"]
        old = restore_judge_carrier(raw)
        archive = old.adapted.native_context.get("aggregate")
        if archive is None:
            raise ValueError("REPLAY_MULTIRound_ARCHIVE_REQUIRED")
        before = digest(archive)
        source_before = digest({eid: e["native"] for eid, e in old.adapted.evidence_map.items()})
        round_ = old.adapted.judge_input["search_rounds_completed"]
        if len(archive["search_rounds"]) != round_:
            raise ValueError("REPLAY_ROUND_MISMATCH")
        model = raw["telemetry"].get("model")
        # Derive output config from the saved request when available.
        saved = [r for r in ledger if r.get("stage") == "judge"]
        saved_row = saved[round_ - 1] if len(saved) >= round_ else None
        output_cap = (saved_row or {}).get("request", {}).get("generationConfig", {}).get("maxOutputTokens", 4096)
        profile = {"model": model, "max_output_tokens": output_cap}
        baseline_messages = build_judge_messages(old.adapted.judge_input)
        baseline_request = request_for(baseline_messages, profile)
        saved_request = (saved_row or {}).get("request")
        if saved_request is not None and saved_request != baseline_request:
            raise ValueError("REPLAY_BASELINE_REQUEST_DIFFERS_FROM_SAVED_PROVIDER_REQUEST")
        baseline_count = await counter(deepcopy(baseline_request), model=model)
        historical = (saved_row or {}).get("preflight_tokens")
        if historical is None:
            provider = raw["telemetry"].get("provider", {})
            historical = provider.get("input_token_count")
        if historical is None:
            preflight = folder / "generation-budget.preflight.jsonl"
            # Match the legacy provider request digest; do not attach a count from another round.
            expected = (
                __import__("hashlib")
                .sha256(json.dumps(baseline_request, sort_keys=True, ensure_ascii=False).encode("utf-8"))
                .hexdigest()
            )
            if preflight.exists():
                matches = [
                    json.loads(line) for line in preflight.read_text(encoding="utf-8").splitlines() if line.strip()
                ]
                matching = [r for r in matches if r.get("stage") == "judge" and r.get("request_sha256") == expected]
                if matching:
                    historical = matching[-1].get("input_token_count")
        row = {
            "round": round_,
            "archive_evidence": len(old.adapted.evidence_map),
            "baseline_prompt_bytes": len(canonical_json(baseline_messages)),
            "baseline_input_tokens_historical_provider": historical,
            "baseline_input_count_offline": baseline_count,
            "count_method": count_method,
            "measurement_notice": "Offline counter result; not proof of <=16000 Gemini tokens.",
            "baseline_request_matches_saved": saved_request == baseline_request if saved_request is not None else None,
        }
        try:
            packed, request = await ContextPacker(
                counter,
                profile=profile,
                config=config,
                count_method=count_method,
            ).pack(old.adapted)
            manifest = packed.native_context["manifest"]
            packed_bytes = len(canonical_json(judge_messages(packed.judge_input)))
            restore_judge_carrier(
                asdict(
                    NativeJudgeResult(
                        packed,
                        error_result("OFFLINE_NO_NEW_VERDICT"),
                        {},
                    )
                )
            )
            try:
                validate_output(old.judge_result, packed.judge_input)
                replay_status = (
                    "OLD_ERROR_ONLY_NO_VERDICT"
                    if old.judge_result["status"] == "ERROR"
                    else "OLD_OUTPUT_VALID_FOR_SELECTED_SCOPE;NOT_A_NEW_MODEL_VERDICT"
                )
            except JudgeError as exc:
                replay_status = "OLD_OUTPUT_REJECTED:" + exc.code
            row.update(
                selected=len(manifest["selected_evidence_ids"]),
                omitted=len(manifest["omitted_evidence_ids"]),
                issues_with_selected=sum(bool(m["evidence_ids"]) for m in manifest["issue_selected"]),
                conflict_groups_kept=sum(c["status"] == "KEPT" for c in manifest["conflicts"]),
                conflict_groups_omitted=sum(c["status"] != "KEPT" for c in manifest["conflicts"]),
                packed_prompt_bytes=packed_bytes,
                byte_reduction_percent=round(100 * (1 - packed_bytes / row["baseline_prompt_bytes"]), 2),
                packed_input_count_offline=manifest["actual_input_tokens"],
                offline_count_reduction_percent=round(100 * (1 - manifest["actual_input_tokens"] / baseline_count), 2),
                count_calls=sum(r["tokens"] is not None for r in manifest["count_trace"]),
                repacks=len(manifest["count_trace"]) - 1,
                budget_status="FITS_INJECTED_COUNTER_WITH_RESERVE",
                old_output_replay=replay_status,
                request_digest=digest(request),
            )
            carriers.append({"round": round_, "adapted": asdict(packed)})
        except PackingError as exc:
            row.update(budget_status=exc.code, diagnostic=exc.diagnostic)
        row["archive_hash_unchanged"] = before == digest(archive)
        row["source_hashes_unchanged"] = source_before == digest(
            {eid: e["native"] for eid, e in old.adapted.evidence_map.items()}
        )
        rows.append(row)
    first = json.loads(files[0].read_text(encoding="utf-8"))["output"]["adapted"]
    return {
        "run_folder": str(folder),
        "question": first["judge_input"]["question"],
        "as_of_date": first["judge_input"]["as_of_date"],
        "top_k": first["native_context"]["aggregate"]["options"]["top_k"],
        "rounds": rows,
    }, carriers


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--run", type=Path, required=True)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--max-input-tokens", type=int, default=16000)
    cli.add_argument("--reserve-tokens", type=int, default=512)
    cli.add_argument("--max-counts", type=int, default=12)
    args = cli.parse_args()
    report, _ = asyncio.run(
        replay_run(
            args.run,
            counter=offline_estimate,
            count_method=OFFLINE_METHOD,
            config=PackingConfig(args.max_input_tokens, args.reserve_tokens, args.max_counts),
        )
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()

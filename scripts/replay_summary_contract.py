"""Replay saved Summary responses offline; never constructs a live provider."""

import argparse
import json
from pathlib import Path

from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.verify.adapter import bind_native, restore_carrier


def replay(run, retry_response=None):
    value = json.loads(next(run.glob("*summary-started.json")).read_text(encoding="utf-8"))["input"]
    records = json.loads((run / "generation-budget.json").read_text(encoding="utf-8"))
    record = next(r for r in records if r["stage"] == "summary")
    raw = "".join(p.get("text", "") for p in record["raw_response"]["candidates"][0]["content"]["parts"])
    telemetry = {}
    result = SummaryAgent(FixtureSummaryProvider(raw)).summarize(value, telemetry=telemetry)
    attempts = [{"result": result, "telemetry": telemetry}]
    if retry_response is not None and result["status"] == "ERROR":
        feedback = {
            "error_code": telemetry.get("error_code"),
            "diagnostic": telemetry.get("scope_diagnostic"),
            "reference_diagnostics": telemetry.get("reference_diagnostics", []),
        }
        telemetry = {}
        result = SummaryAgent(FixtureSummaryProvider(json.loads(retry_response.read_text(encoding="utf-8")))).summarize(
            value, telemetry=telemetry, correction_feedback=feedback
        )
        attempts.append({"result": result, "telemetry": telemetry})
    binding = "NOT_RUN"
    if result["status"] != "ERROR":
        bind_native(result, restore_carrier(value["carrier"])).recheck()
        binding = "PASSED"
    return {"offline": True, "semantic_verification": "NOT_RUN", "binding": binding, "attempts": attempts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--retry-response", type=Path)
    parser.add_argument("--output", type=Path, default=Path("tmp/summary-offline-check.json"))
    args = parser.parse_args()
    report = replay(args.run, args.retry_response)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for index, attempt in enumerate(report["attempts"], 1):
        diagnostic = attempt["telemetry"].get("scope_diagnostic", {})
        print(
            json.dumps(
                {
                    "attempt": index,
                    "status": attempt["result"]["status"],
                    "error": attempt["result"]["error"],
                    "violations": diagnostic.get("violations", []),
                },
                ensure_ascii=True,
            )
        )
    print("Binding:", report["binding"], "| semantic/legal verification: NOT_RUN")
    print("Report:", args.output)
    return 0 if report["attempts"][-1]["result"]["status"] != "ERROR" else 1


if __name__ == "__main__":
    raise SystemExit(main())

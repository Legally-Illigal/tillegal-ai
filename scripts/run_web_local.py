"""Run the same AI web profile as the local integration, without storing secrets."""

import os
from pathlib import Path

from dotenv import load_dotenv

WEB_PROFILE = {
    "SUPABASE_AUTO_MIGRATE": "false",
    "VBPL_API_WORKER_ENABLED": "false",
    "LANGGRAPH_CHECKPOINTER_ENABLED": "false",
    "ORCHESTRATOR_LIVE_ENABLED": "true",
    "ORCHESTRATOR_SINGLE_AGENT_FULL_ENABLED": "true",
    "ORCHESTRATOR_JUDGE_INPUT_TOKEN_LIMIT": "15000",
    "HOST": "127.0.0.1",
    "PORT": "8000",
}


def main():
    root = Path(__file__).resolve().parents[1]
    load_dotenv(root / ".env", override=True)
    if not os.environ.get("AI_SERVICE_TOKEN", "").strip():
        raise SystemExit("Set AI_SERVICE_TOKEN in .env to the same service token used by BE.")
    os.environ.update(WEB_PROFILE)
    import uvicorn

    uvicorn.run("src.main:app", host="127.0.0.1", port=8000, log_level="info")


if __name__ == "__main__":
    main()

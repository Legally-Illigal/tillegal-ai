"""Retry FAILED ingestions from a topic-crawl report. Usage: python retry_failed_crawl.py <report.json>"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

from dotenv import load_dotenv

load_dotenv()

from src.application.services.vbpl_document_ingestion_service import SearchDocumentUrl
from scripts.crawl_vbpl_topic import create_ingestor

MAX_ATTEMPTS = 3
PAUSE_SECONDS = 2.0


async def main(report_path: Path) -> int:
    data = json.loads(report_path.read_text(encoding="utf-8"))
    failed = [r for r in data.get("ingestion_results", []) if r.get("status") == "FAILED"]
    if not failed:
        print("Không có mục FAILED nào trong báo cáo.")
        return 0

    print(f"Retry {len(failed)} văn bản FAILED từ {report_path.name}\n")
    ingestion_service = create_ingestor()
    results: list[dict[str, object]] = []
    ok = 0

    for i, item in enumerate(failed, 1):
        url = str(item["url"])
        title = str(item["title"])
        print(f"--- [{i}/{len(failed)}] {title[:70]}")
        status = "FAILED"
        error = ""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                outcome = await ingestion_service.ingest(SearchDocumentUrl(url=url, search_job_id=f"retry-{report_path.stem}"))
                indexing = outcome.get("markdown_indexing") or {}
                print(f"    OK (attempt {attempt}): {indexing.get('chunk_count', 0)} chunks")
                status, error = "SUCCEEDED", ""
                ok += 1
                break
            except Exception as e:  # noqa: BLE001
                error = f"{type(e).__name__}: {e}"
                print(f"    attempt {attempt} FAILED: {error[:150]}")
                if attempt < MAX_ATTEMPTS:
                    await asyncio.sleep(PAUSE_SECONDS * attempt)
        results.append({"url": url, "title": title, "status": status, "error": error})
        await asyncio.sleep(PAUSE_SECONDS)

    out = report_path.with_name(f"{report_path.stem}_retry.json")
    out.write_text(
        json.dumps({"source_report": report_path.name, "results": results}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\nRetry xong: {ok}/{len(failed)} thành công. Báo cáo: {out}")
    return 0 if ok == len(failed) else 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main(Path(sys.argv[1]))))

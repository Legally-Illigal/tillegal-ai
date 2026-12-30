"""Bounded API service around the existing history and legal workflow; no shared request state."""

import asyncio
import json
import logging
import time
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from typing import Any

from src.application.dto.chat import ConsultationResponse
from src.application.services.consultation_errors import (
    BUSY,
    INTERNAL,
    TIMEOUT,
    UNAVAILABLE,
    ConsultationExecutionError,
    failure_for_codes,
    workflow_failure,
)
from src.applications.tillegal.agents.response.renderer import safe_source_url, source_location
from src.applications.tillegal.agents.verify.integration import SOFT_VERIFY_CODES
from src.applications.tillegal.agents.verify.temporal import citation_reported_validity, citation_validity
from src.applications.tillegal.conversation import ContextResolutionError
from src.application.services.stage_details import build_stage_detail
from src.applications.tillegal.graphs.display import render_workflow_display
from src.applications.tillegal.runtime_profile import build_live_workflow, profile_for_mode
from src.framework.observability.events import log_event
from src.framework.runtime.execution_context import ExecutionContext

# Graph node name -> (stage key, human label) emitted as SSE "status" events.
STAGE_LABELS = {
    "query": ("query", "Phân tích câu hỏi"),
    "search": ("search", "Tra cứu văn bản pháp luật"),
    "accumulate": ("search", "Tổng hợp căn cứ pháp lý"),
    "judge": ("judge", "Đánh giá căn cứ pháp lý"),
    "judge_retry": ("judge", "Đánh giá lại căn cứ pháp lý"),
    "refine": ("refine", "Tinh chỉnh truy vấn"),
    "summary": ("summary", "Soạn câu trả lời"),
    "summary_retry": ("summary", "Chỉnh sửa câu trả lời"),
    "verify": ("verify", "Kiểm chứng trích dẫn"),
    "recover": ("verify", "Khôi phục sau kiểm chứng"),
    "revise_draft": ("verify", "Chỉnh sửa bản nháp"),
    "post_verify_search": ("verify", "Tra cứu bổ sung"),
    "verify_retry": ("verify", "Kiểm chứng lại trích dẫn"),
    "finalize": ("finalize", "Hoàn tất"),
}


class ConsultationUnavailableError(ConsultationExecutionError):
    def __init__(self, code=None):
        super().__init__(UNAVAILABLE)


class ConsultationBusyError(ConsultationExecutionError):
    def __init__(self, code=None):
        super().__init__(BUSY)


class ChatService:
    def __init__(self, settings, *, factory=None, retrieval_service=None):
        self.settings = settings
        self.factory = factory
        self.retrieval_service = retrieval_service
        self.inflight = 0
        self.closed = False
        self.tasks = set()

    async def close(self):
        self.closed = True
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def consult(self, request, request_id, profile_override=None):
        if self.closed:
            raise ConsultationUnavailableError("QA_SERVICE_CLOSED")
        orchestrator = self.settings.orchestrator
        if profile_override == "lean":
            from src.core.config import lean_orchestrator

            orchestrator = lean_orchestrator(orchestrator)
        profile = profile_for_mode(orchestrator, request.workflow_mode)
        if self.factory is None and not profile.live_enabled:
            raise ConsultationUnavailableError("QA_LIVE_DISABLED")
        # No await between test and increment: admission is atomic on the owner loop.
        # Reject excess work immediately rather than queueing indefinitely.
        if self.inflight >= profile.max_inflight:
            raise ConsultationBusyError("QA_SERVICE_BUSY")
        self.inflight += 1
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            return await self._execute_consultation(request, request_id, profile)
        finally:
            self.tasks.discard(task)
            self.inflight -= 1

    async def _execute_consultation(self, request, request_id, profile, *, progress=None, day=None, run_id=None):
        """Build the workflow, run it once, and map the result to ConsultationResponse.

        Admission (closed/live/busy) is the caller's responsibility.
        """
        building = True
        try:
            day = day or request.as_of_date or datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
            run_id = run_id or "consult-" + uuid4().hex
            started = time.perf_counter()
            log_event(
                "consultation_started",
                component="consultation.service",
                run_id=run_id,
                workflow_mode=request.workflow_mode,
                input_chars=len(request.prompt),
                history_turns=len(request.history),
            )
            context = ExecutionContext(run_id=run_id, request_id=request_id)
            if self.factory is not None:
                service = self.factory(profile, day, run_id)
            else:
                # Per-run ledger and providers, built on the serving ASGI event loop.
                folder = Path(__file__).resolve().parents[3] / "tmp" / "consultation-runs" / run_id
                service = build_live_workflow(
                    profile,
                    settings=self.settings,
                    as_of_date=day,
                    run_folder=folder,
                    allow_live=profile.live_enabled,
                    conversation=True,
                    retrieval_service=self.retrieval_service,
                )
            building = False
            try:
                result = await service.execute(
                    request.prompt,
                    context,
                    history=[t.model_dump() for t in request.history],
                    timeout_seconds=profile.timeout_seconds,
                    progress=progress,
                )
            except asyncio.CancelledError:
                context.cancellation_token.cancel("API_CANCELLED")
                raise
            output = result.workflow_output
            if output is not None:
                failure = workflow_failure(output)
                if failure is not None:
                    report = getattr(output, "verification_report", None) or {}
                    logging.getLogger("tillegal.consultation").error(
                        "consultation workflow errors run_id=%s codes=%s stop=%s status=%s "
                        "verify_run=%s report_errors=%s claim_status=%s",
                        run_id,
                        sorted(getattr(output, "errors", []) or []),
                        getattr(output, "stop_reason", None),
                        output.workflow_status,
                        report.get("run_status"),
                        json.dumps(report.get("errors", []), ensure_ascii=False)[:600],
                        json.dumps(
                            [
                                {"id": c.get("claim_id"), "s": c.get("verification_status"), "e": c.get("errors")}
                                for c in report.get("claim_reports", [])
                            ],
                            ensure_ascii=False,
                        )[:800],
                    )
                    raise ConsultationExecutionError(failure, run_id=run_id)
            citations = []
            if output and output.summary_output:
                for index, item in enumerate(output.summary_output.get("citations", []), 1):
                    citations.append(
                        {
                            "id": item["citation_id"],
                            "index": index,
                            "documentTitle": item.get("title"),
                            "articleReference": "; ".join(source_location(item)) or None,
                            "sourceUrl": safe_source_url(item.get("source_url")),
                            "citedText": item.get("content"),
                            "evidenceScope": {
                                **item.get("source_metadata", {}).get(
                                    "document_lookup_scope",
                                    item.get("source_metadata", {}).get(
                                        "evidence_objective",
                                        {"role": "CURRENT_ADVICE_CANDIDATE", "legal_validity": "UNVERIFIED"},
                                    ),
                                ),
                                "issue_ids": list(
                                    dict.fromkeys(
                                        i
                                        for claim in output.summary_output["claims"]
                                        if item["citation_id"] in claim["citation_ids"]
                                        for i in claim["issue_ids"]
                                    )
                                ),
                                "historical_text_facts": [
                                    {"claim_id": claim["claim_id"], **support}
                                    for claim in output.summary_output["claims"]
                                    for support in claim.get("evidence_support", [])
                                    if support["evidence_id"] == item["evidence_id"]
                                ],
                            },
                            "validityStatus": (
                                citation_validity(output.verification_report, item["citation_id"])
                                if profile.check_temporal
                                else "unknown"
                            ),
                            "reportedValidity": citation_reported_validity(
                                output.verification_report, item, date.fromisoformat(str(output.as_of_date))
                            )
                            if profile.check_temporal
                            else None,
                        }
                    )
            stop_reason = output.stop_reason if output else result.resolution.reason_code
            log_event(
                "consultation_completed",
                component="consultation.service",
                run_id=run_id,
                duration_ms=round((time.perf_counter() - started) * 1000),
                workflow_status=result.workflow_status,
                stop_reason=stop_reason,
                citation_count=len(citations),
                verification_status=output.verification_status if output else "NOT_RUN",
            )
            verify_report = output.verification_report if output else None
            return ConsultationResponse(
                content=(
                    render_workflow_display(output, temporal_enabled=profile.check_temporal, web_compatible=True)
                    if output
                    else result.resolution.clarification
                ),
                citations=citations,
                request_id=result.request_id,
                run_id=result.run_id,
                as_of_date=day.isoformat(),
                workflow_status=result.workflow_status,
                history_used=result.resolution.history_used,
                used_history_turns=result.resolution.used_history_turns,
                verification_status=output.verification_status if output else "NOT_RUN",
                verification_overall_status=(
                    verify_report["overall_status"] if output and verify_report else None
                ),
                verification_soft_partial=(
                    output is not None
                    and output.verification_status == "PARTIAL"
                    and verify_report is not None
                    and not ({e.get("code") for e in verify_report.get("errors", [])} - SOFT_VERIFY_CODES)
                ),
                stop_reason=stop_reason,
            )
        except ConsultationExecutionError:
            raise
        except TimeoutError:
            raise ConsultationExecutionError(TIMEOUT, run_id=run_id) from None
        except ContextResolutionError as exc:
            raise ConsultationExecutionError(failure_for_codes([exc.code]), run_id=run_id) from None
        except Exception as exc:
            # Known configuration failures are isolated to the construction boundary.
            if not (building and isinstance(exc, ValueError)):
                logging.getLogger("tillegal.consultation").exception("consultation internal error run_id=%s", run_id)
            raise ConsultationExecutionError(
                UNAVAILABLE if building and isinstance(exc, ValueError) else INTERNAL, run_id=run_id
            ) from None

    @staticmethod
    def _error_payload(failure, request_id, run_id):
        return {
            "schema_version": "consultation-error-v1",
            "request_id": request_id,
            "run_id": run_id,
            "error": {"code": failure.code, "message": failure.message, "retryable": failure.retryable},
            "partial_result": None,
        }

    async def consult_stream(self, request, request_id, profile_override=None):
        """Yield (event, payload) tuples for the SSE stream: meta, status*, citations, then done/error."""
        if self.closed:
            yield ("error", self._error_payload(UNAVAILABLE, request_id, None))
            return
        orchestrator = self.settings.orchestrator
        if profile_override == "lean":
            from src.core.config import lean_orchestrator

            orchestrator = lean_orchestrator(orchestrator)
        profile = profile_for_mode(orchestrator, request.workflow_mode)
        if self.factory is None and not profile.live_enabled:
            yield ("error", self._error_payload(UNAVAILABLE, request_id, None))
            return
        if self.inflight >= profile.max_inflight:
            yield ("error", self._error_payload(BUSY, request_id, None))
            return
        self.inflight += 1
        queue: asyncio.Queue = asyncio.Queue()
        run_started = time.perf_counter()

        async def progress(node_name, delta):
            elapsed_ms = round((time.perf_counter() - run_started) * 1000)
            log_event(
                "pipeline_stage",
                component="consultation.service",
                run_id=run_id,
                node=node_name,
                elapsed_ms=elapsed_ms,
            )
            queue.put_nowait((node_name, delta))

        exec_task = None
        try:
            day = request.as_of_date or datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
            run_id = "consult-" + uuid4().hex
            yield (
                "meta",
                {
                    "request_id": request_id,
                    "run_id": run_id,
                    "workflow_mode": request.workflow_mode,
                    "as_of_date": day.isoformat(),
                },
            )
            exec_task = asyncio.create_task(
                self._execute_consultation(request, request_id, profile, progress=progress, day=day, run_id=run_id)
            )
            self.tasks.add(exec_task)
            detail_plan: Any = None
            while True:
                getter = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({getter, exec_task}, return_when=asyncio.FIRST_COMPLETED)
                if getter in done:
                    node_name, node_delta = getter.result()
                    stage, label = STAGE_LABELS.get(node_name, (node_name, node_name))
                    status_payload: dict[str, object] = {
                        "stage": stage,
                        "label": label,
                        "at": datetime.now(UTC).isoformat(),
                    }
                    if isinstance(node_delta, dict):
                        latest_plan = node_delta.get("plan") or node_delta.get("canonical_plan")
                        if latest_plan is not None:
                            detail_plan = latest_plan
                    detail = build_stage_detail(node_name, node_delta, plan=detail_plan)
                    if detail is not None:
                        status_payload["detail"] = detail
                    yield ("status", status_payload)
                if exec_task in done:
                    getter.cancel()
                    break
            response = exec_task.result()
        except ConsultationExecutionError as exc:
            yield ("error", self._error_payload(exc.failure, request_id, exc.run_id))
            return
        except asyncio.CancelledError:
            if exec_task is not None and not exec_task.done():
                exec_task.cancel()
            raise
        except TimeoutError:
            yield ("error", self._error_payload(TIMEOUT, request_id, run_id))
            return
        except ContextResolutionError as exc:
            yield ("error", self._error_payload(failure_for_codes([exc.code]), request_id, run_id))
            return
        except Exception:
            logging.getLogger("tillegal.consultation").exception("consultation stream internal error run_id=%s", run_id)
            yield ("error", self._error_payload(INTERNAL, request_id, run_id))
            return
        finally:
            if exec_task is not None and not exec_task.done():
                exec_task.cancel()
            self.tasks.discard(exec_task)
            self.inflight -= 1
        done_payload = response.model_dump(mode="json", by_alias=True)
        log_event(
            "consultation_stream_completed",
            component="consultation.service",
            run_id=run_id,
            duration_ms=round((time.perf_counter() - run_started) * 1000),
            workflow_status=response.workflow_status,
            stop_reason=response.stop_reason,
            citation_count=len(response.citations),
        )
        yield ("citations", {"citations": done_payload["citations"]})
        yield ("done", done_payload)

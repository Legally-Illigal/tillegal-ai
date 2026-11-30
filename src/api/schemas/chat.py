"""Consultation boundary: callers supply conversation data, never runtime controls."""

from datetime import date
from typing import Literal

from pydantic import ConfigDict, Field

from src.application.dto.chat import ConsultationResponse as ConsultationResponse
from src.applications.tillegal.conversation import ConversationRequest


class ConsultationRequest(ConversationRequest):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "prompt": "Câu hỏi pháp luật cần được kiểm tra",
                    "workflow_mode": "multi_agent",
                    "history": [],
                    "as_of_date": "2026-11-30",
                }
            ]
        }
    )
    workflow_mode: Literal["single_agent", "multi_agent"] = "single_agent"
    as_of_date: date | None = Field(default=None, strict=False)

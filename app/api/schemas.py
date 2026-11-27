"""Validated request bodies for financial API routes."""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..domain.types import Frequency


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PurchasePreviewRequest(StrictModel):
    total_inr: str = Field(min_length=1, max_length=24)


class PurchaseConfirmRequest(StrictModel):
    proposal_id: str = Field(min_length=1, max_length=64)


class SipPreviewRequest(StrictModel):
    total_inr: str = Field(min_length=1, max_length=24)
    frequency: Frequency = Field(strict=False)
    start_date: date | None = None
    anchor_day: int | None = Field(default=None, ge=1, le=31)

    @field_validator("start_date", mode="before")
    @classmethod
    def parse_calendar_date(cls, value: object) -> date | None:
        if value is None:
            return None
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("Use YYYY-MM-DD for a SIP start date.")
        return date.fromisoformat(value)


class SipConfirmRequest(StrictModel):
    proposal_id: str = Field(min_length=1, max_length=64)


class SipTransitionRequest(StrictModel):
    expected_version: int = Field(ge=1)


class ChatRequest(StrictModel):
    message: str = Field(min_length=1)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=64)


class MemoryRequest(StrictModel):
    key: str = Field(min_length=1, max_length=32)
    value: str = Field(min_length=1, max_length=32)
    consent: bool


class DocumentUploadRequest(StrictModel):
    title: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=32_768)
    synthetic: bool = False


class SupportTicketRequest(StrictModel):
    category: Literal["question", "purchase", "sip", "account"]
    turn_id: str | None = Field(default=None, min_length=1, max_length=64)


class TicketResolutionRequest(StrictModel):
    resolution: Literal["answered", "closed"]


class FeedbackRequest(StrictModel):
    turn_id: str = Field(min_length=1, max_length=64)
    rating: Literal["helpful", "unhelpful"]


class WritePauseRequest(StrictModel):
    paused: bool

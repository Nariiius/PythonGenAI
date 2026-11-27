"""Validated request bodies for financial API routes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class PurchasePreviewRequest(StrictModel):
    total_inr: str = Field(min_length=1, max_length=24)


class PurchaseConfirmRequest(StrictModel):
    proposal_id: str = Field(min_length=1, max_length=64)

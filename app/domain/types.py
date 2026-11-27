"""Shared domain records.

Only the standard library is imported here.  Records are frozen so a caller
cannot mutate financial terms after they have been shown to a user.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any


class Frequency(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class Intent(StrEnum):
    GOLD_QA = "gold_qa"
    PRICE_QUOTE = "price_quote"
    BUY_INTENT = "buy_intent"
    SIP_INTENT = "sip_intent"
    SIP_PAUSE = "sip_pause"
    SIP_RESUME = "sip_resume"
    SIP_CANCEL = "sip_cancel"
    SUPPORT = "support"
    TAX_OR_FINANCE_OOB = "tax_or_finance_oob"
    OFF_TOPIC = "off_topic"
    ABUSE = "abuse"
    CLARIFY = "clarify"


class Language(StrEnum):
    EN = "en"
    HINGLISH = "hinglish"


@dataclass(frozen=True)
class Caller:
    user_id: str
    tenant_id: str
    role: str

    @property
    def is_operator(self) -> bool:
        return self.role == "operator"


@dataclass(frozen=True)
class MoneyBreakdown:
    total_inr: Decimal
    gold_value_inr: Decimal
    gst_inr: Decimal
    buy_price_per_gram: Decimal
    grams: Decimal

    def as_strings(self) -> dict[str, str]:
        return {
            "total_inr": format(self.total_inr, ".2f"),
            "gold_value_inr": format(self.gold_value_inr, ".2f"),
            "gst_inr": format(self.gst_inr, ".2f"),
            "buy_price_per_gram": format(self.buy_price_per_gram, ".2f"),
            "grams": format(self.grams, ".4f"),
        }


@dataclass(frozen=True)
class PriceSnapshot:
    status: str
    price_inr_per_gram: Decimal | None
    observed_at: datetime | None
    price_source: str
    price_stale: bool
    simulated: bool = True

    @property
    def usable(self) -> bool:
        return self.status == "available" and self.price_inr_per_gram is not None


@dataclass(frozen=True)
class PurchaseTerms:
    total_inr: Decimal
    breakdown: MoneyBreakdown
    price: PriceSnapshot
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class PurchaseProposal:
    proposal_id: str
    terms: PurchaseTerms
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class Receipt:
    ledger_tx_id: str
    kind: str
    total_inr: Decimal
    gold_value_inr: Decimal
    gst_inr: Decimal
    buy_price_per_gram: Decimal
    grams: Decimal
    price_source: str
    price_observed_at: datetime
    committed_at: datetime
    proposal_id: str | None = None
    sip_id: str | None = None
    scheduled_date: date | None = None

    @property
    def breakdown(self) -> MoneyBreakdown:
        return MoneyBreakdown(
            total_inr=self.total_inr,
            gold_value_inr=self.gold_value_inr,
            gst_inr=self.gst_inr,
            buy_price_per_gram=self.buy_price_per_gram,
            grams=self.grams,
        )

    @property
    def price(self) -> PriceSnapshot:
        return PriceSnapshot(
            status="available",
            price_inr_per_gram=self.buy_price_per_gram,
            observed_at=self.price_observed_at,
            price_source=self.price_source,
            price_stale=False,
        )


@dataclass(frozen=True)
class SipRequest:
    total_inr: Decimal
    frequency: Frequency
    start_date: date | None = None
    anchor_day: int | None = None


@dataclass(frozen=True)
class ScheduleTerms:
    total_inr: Decimal
    frequency: Frequency
    requested_start_date: date | None
    start_date: date
    anchor_day: int | None
    adjusted: bool
    next_dates: tuple[date, date, date]
    created_at: datetime | None = None
    expires_at: datetime | None = None


@dataclass(frozen=True)
class SipProposal:
    proposal_id: str
    terms: ScheduleTerms
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class SipView:
    sip_id: str
    owner_user_id: str
    status: str
    version: int
    total_inr: Decimal
    frequency: Frequency
    start_date: date
    anchor_day: int | None
    next_run_date: date | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class SlotResult:
    status: str
    receipt: Receipt | None = None
    sip_id: str | None = None
    scheduled_date: date | None = None
    reason_code: str | None = None


@dataclass(frozen=True)
class RunSummary:
    attempted: int
    committed: int
    replayed: int
    skipped: int
    blocked: int
    has_more: bool
    receipt_ids: tuple[str, ...] = ()
    reason_code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempted": self.attempted,
            "committed": self.committed,
            "replayed": self.replayed,
            "skipped": self.skipped,
            "blocked": self.blocked,
            "has_more": self.has_more,
            "receipt_ids": list(self.receipt_ids),
            "reason_code": self.reason_code,
        }


@dataclass(frozen=True)
class Page:
    items: tuple[Any, ...]
    limit: int
    offset: int
    has_more: bool


@dataclass(frozen=True)
class Citation:
    source_id: str
    title: str
    url: str
    checked_date: date
    excerpt: str


@dataclass(frozen=True)
class Action:
    kind: str
    label: str
    proposal_id: str | None = None
    sip_id: str | None = None
    expected_version: int | None = None


@dataclass(frozen=True)
class DraftTurn:
    reply: str
    intent: Intent
    language: Language
    outcome: str
    actions: tuple[Action, ...] = ()
    citations: tuple[Citation, ...] = ()
    proposal_id: str | None = None
    quote: MoneyBreakdown | None = None
    price: PriceSnapshot | None = None
    reason_code: str | None = None
    model_mode: str = "offline"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Turn:
    conversation_id: str
    turn_id: str
    reply: str
    created_at: datetime
    language: Language
    intent: Intent
    model_mode: str
    outcome: str
    citations: tuple[Citation, ...]
    actions: tuple[Action, ...]
    proposal_id: str | None = None
    quote: MoneyBreakdown | None = None
    price: PriceSnapshot | None = None
    reason_code: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class DomainError(Exception):
    """HTTP-independent typed failure."""

    def __init__(self, code: str, message: str, *, status: int = 409, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


class AmountError(DomainError):
    pass


class PriceUnavailable(DomainError):
    def __init__(self, message: str = "A usable gold price is temporarily unavailable."):
        super().__init__("price_unavailable", message, status=503)


class QuoteExpired(DomainError):
    def __init__(self, message: str = "This quote has expired. Request a fresh quote."):
        super().__init__("quote_expired", message, status=409)

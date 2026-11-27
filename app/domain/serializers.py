"""Explicit domain-to-JSON mapping.

Money never leaves the domain as a float.  Every value is already rounded and
is serialized at its fixed scale.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from .clock import utc_now_iso
from .types import (
    Citation,
    MoneyBreakdown,
    PriceSnapshot,
    PurchaseProposal,
    Receipt,
    ScheduleTerms,
    SipProposal,
    SipView,
    Turn,
)


def money_dict(value: MoneyBreakdown) -> dict[str, str]:
    return value.as_strings()


def price_dict(value: PriceSnapshot) -> dict:
    return {
        "status": value.status,
        "simulated": True,
        "price_inr_per_gram": (
            format(value.price_inr_per_gram, ".2f") if value.price_inr_per_gram is not None else None
        ),
        "observed_at": utc_now_iso(value.observed_at) if value.observed_at else None,
        "price_source": value.price_source,
        "price_stale": value.price_stale,
    }


def proposal_dict(value: PurchaseProposal) -> dict:
    return {
        "proposal_id": value.proposal_id,
        "kind": "purchase",
        "status": "pending",
        "expires_at": utc_now_iso(value.expires_at),
        "breakdown": money_dict(value.terms.breakdown),
        "price": price_dict(value.terms.price),
        "simulated": True,
    }


def receipt_dict(value: Receipt) -> dict:
    return {
        "ledger_tx_id": value.ledger_tx_id,
        "kind": value.kind,
        "status": "committed",
        "simulated": True,
        "breakdown": money_dict(value.breakdown),
        "price": price_dict(value.price),
        "committed_at": utc_now_iso(value.committed_at),
        "proposal_id": value.proposal_id,
        "sip_id": value.sip_id,
        "scheduled_date": value.scheduled_date.isoformat() if value.scheduled_date else None,
    }


def sip_terms_dict(value: ScheduleTerms) -> dict:
    return {
        "total_inr": format(value.total_inr, ".2f"),
        "frequency": value.frequency.value,
        "requested_start_date": (
            value.requested_start_date.isoformat() if value.requested_start_date else None
        ),
        "start_date": value.start_date.isoformat(),
        "anchor_day": value.anchor_day,
        "adjusted": value.adjusted,
        "next_dates": [item.isoformat() for item in value.next_dates],
    }


def sip_proposal_dict(value: SipProposal) -> dict:
    return {
        "proposal_id": value.proposal_id,
        "kind": "sip",
        "status": "pending",
        "expires_at": utc_now_iso(value.expires_at),
        **sip_terms_dict(value.terms),
        "simulated": True,
    }


def sip_view_dict(value: SipView) -> dict:
    return {
        "sip_id": value.sip_id,
        "status": value.status,
        "version": value.version,
        "total_inr": format(value.total_inr, ".2f"),
        "frequency": value.frequency.value,
        "start_date": value.start_date.isoformat(),
        "anchor_day": value.anchor_day,
        "next_run_date": value.next_run_date.isoformat() if value.next_run_date else None,
        "created_at": utc_now_iso(value.created_at),
        "updated_at": utc_now_iso(value.updated_at),
        "simulated": True,
    }


def citation_dict(value: Citation) -> dict:
    return {
        "source_id": value.source_id,
        "title": value.title,
        "url": value.url,
        "checked_date": value.checked_date.isoformat(),
        "excerpt": value.excerpt,
    }


def action_dict(value) -> dict:
    return {
        "kind": value.kind,
        "label": value.label,
        "proposal_id": value.proposal_id,
        "sip_id": value.sip_id,
        "expected_version": value.expected_version,
    }


def turn_dict(value: Turn) -> dict:
    return {
        "conversation_id": value.conversation_id,
        "turn_id": value.turn_id,
        "reply": value.reply,
        "created_at": utc_now_iso(value.created_at),
        "language": value.language.value,
        "intent": value.intent.value,
        "model_mode": value.model_mode,
        "outcome": value.outcome,
        "citations": [citation_dict(item) for item in value.citations],
        "actions": [action_dict(item) for item in value.actions],
        "proposal": value.metadata.get("proposal") if value.metadata else None,
        "quote": money_dict(value.quote) if value.quote else None,
        "price": price_dict(value.price) if value.price else None,
        "reason_code": value.reason_code,
    }


def parse_decimal(value: str) -> Decimal:
    return Decimal(value)


def parse_dt(value: str) -> datetime:
    from .clock import parse_utc

    return parse_utc(value)


def parse_date(value: str) -> date:
    return date.fromisoformat(value)

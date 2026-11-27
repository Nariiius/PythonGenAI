"""Purchase preview, explicit confirmation and owned ledger reads."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import suppress
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal

from ..infra.db import write_tx
from .clock import parse_utc, utc_now_iso
from .guards import price_outage, require_writes_allowed
from .idempotency import (
    ReplayIntent,
    StoredResponse,
    apply_replay,
    find_replay,
    save_result,
)
from .money import calculate_purchase, parse_amount
from .pricing import check_locked_price, fetch_price
from .serializers import money_dict, proposal_dict, receipt_dict
from .types import (
    Caller,
    DomainError,
    MoneyBreakdown,
    Page,
    PriceSnapshot,
    PurchaseProposal,
    PurchaseTerms,
    Receipt,
)


def terms_to_json(terms: PurchaseTerms) -> str:
    return json.dumps(
        {
            "total_inr": format(terms.total_inr, ".2f"),
            "breakdown": money_dict(terms.breakdown),
            "price": {
                "price_inr_per_gram": format(terms.price.price_inr_per_gram, ".2f"),
                "observed_at": utc_now_iso(terms.price.observed_at),
                "price_source": terms.price.price_source,
                "price_stale": terms.price.price_stale,
            },
            "created_at": utc_now_iso(terms.created_at),
            "expires_at": utc_now_iso(terms.expires_at),
        },
        separators=(",", ":"),
    )


def terms_from_json(raw: str) -> PurchaseTerms:
    data = json.loads(raw)
    breakdown = data["breakdown"]
    price = data["price"]
    return PurchaseTerms(
        total_inr=Decimal(data["total_inr"]),
        breakdown=MoneyBreakdown(
            total_inr=Decimal(breakdown["total_inr"]),
            gold_value_inr=Decimal(breakdown["gold_value_inr"]),
            gst_inr=Decimal(breakdown["gst_inr"]),
            buy_price_per_gram=Decimal(breakdown["buy_price_per_gram"]),
            grams=Decimal(breakdown["grams"]),
        ),
        price=PriceSnapshot(
            status="available",
            price_inr_per_gram=Decimal(price["price_inr_per_gram"]),
            observed_at=parse_utc(price["observed_at"]),
            price_source=price["price_source"],
            price_stale=bool(price["price_stale"]),
        ),
        created_at=parse_utc(data["created_at"]),
        expires_at=parse_utc(data["expires_at"]),
    )


def _stored_response(
    services, intent: ReplayIntent, request_id: str, operation: str
) -> StoredResponse | None:
    conn = services.connect()
    try:
        stored = find_replay(conn, intent, services.clock.now())
    finally:
        conn.close()
    if stored is not None:
        services.logger.emit(
            "idempotent_replay",
            request_id=request_id,
            user_id=intent.owner_user_id,
            operation=operation,
            status=stored.http_status,
            idempotency_key=intent.key_digest,
        )
    return stored


def prepare_purchase(
    services, total: Decimal, *, request_id: str = "internal", user_id: str | None = None
) -> PurchaseTerms:
    if total < services.settings.min_purchase_inr or total > services.settings.max_purchase_inr:
        raise DomainError(
            "amount_out_of_range", "Amount is outside the permitted range.", status=422
        )
    snapshot = fetch_price(services, purpose="transaction", request_id=request_id, user_id=user_id)
    if not snapshot.usable or snapshot.observed_at is None:
        raise DomainError(
            "price_unavailable",
            "A usable gold price is temporarily unavailable.",
            status=503,
        )
    breakdown = calculate_purchase(
        total, snapshot.price_inr_per_gram, maximum=services.settings.max_purchase_inr
    )
    now = services.clock.now()
    expires = min(
        now + timedelta(seconds=services.settings.price_ttl_seconds),
        snapshot.observed_at + timedelta(seconds=services.settings.price_ttl_seconds),
    )
    if expires <= now:
        raise DomainError(
            "quote_expired", "This quote has expired. Request a fresh quote.", status=409
        )
    return PurchaseTerms(
        total_inr=total,
        breakdown=breakdown,
        price=snapshot,
        created_at=now,
        expires_at=expires,
    )


def store_purchase_proposal(
    conn,
    services,
    caller: Caller,
    terms: PurchaseTerms,
    *,
    now: datetime,
    request_id: str,
) -> dict:
    available = not (services.settings.simulate_price_outage or price_outage(conn))
    locked = check_locked_price(terms, now, provider_is_available=available)
    terms = replace(terms, price=locked)
    proposal_id = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO proposals(proposal_id, owner_user_id, kind, terms_json, created_at, expires_at)
        VALUES (?, ?, 'purchase', ?, ?, ?)
        """,
        (
            proposal_id,
            caller.user_id,
            terms_to_json(terms),
            utc_now_iso(terms.created_at),
            utc_now_iso(terms.expires_at),
        ),
    )
    from ..infra.audit import record

    record(
        conn,
        event_type="proposal_created",
        request_id=request_id,
        user_id=caller.user_id,
        occurred_at=terms.created_at,
        fields={
            "proposal_id": proposal_id,
            "kind": "purchase",
            "total_inr": format(terms.total_inr, ".2f"),
            "price_source": terms.price.price_source,
            "price_inr_per_gram": format(terms.price.price_inr_per_gram, ".2f"),
        },
    )
    return proposal_dict(
        PurchaseProposal(
            proposal_id=proposal_id,
            terms=terms,
            created_at=terms.created_at,
            expires_at=terms.expires_at,
        )
    )


def preview_purchase(
    services,
    caller: Caller,
    total: Decimal,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    stored = _stored_response(services, intent, request_id, "purchase.preview")
    if stored is not None:
        return apply_replay(stored.payload), True

    terms = prepare_purchase(services, total, request_id=request_id, user_id=caller.user_id)
    with write_tx(services.connect) as conn:
        now = services.clock.now()
        stored = find_replay(conn, intent, now)
        if stored is not None:
            services.logger.emit(
                "idempotent_replay",
                request_id=request_id,
                user_id=caller.user_id,
                operation="purchase.preview",
                status=stored.http_status,
                idempotency_key=intent.key_digest,
            )
            return apply_replay(stored.payload), True
        payload = store_purchase_proposal(
            conn, services, caller, terms, now=now, request_id=request_id
        )
        expires_at = None if intent.explicit else min(terms.expires_at, now + timedelta(seconds=60))
        save_result(conn, intent, payload, now, http_status=201, expires_at=expires_at)
    services.logger.emit(
        "proposal_created",
        request_id=request_id,
        user_id=caller.user_id,
        proposal_id=payload["proposal_id"],
        price_source=payload["price"]["price_source"],
        price_inr_per_gram=payload["price"]["price_inr_per_gram"],
    )
    return payload, False


def _receipt_from_row(row: sqlite3.Row) -> Receipt:
    return Receipt(
        ledger_tx_id=row["ledger_tx_id"],
        kind=row["kind"],
        total_inr=Decimal(row["total_inr"]),
        gold_value_inr=Decimal(row["gold_value_inr"]),
        gst_inr=Decimal(row["gst_inr"]),
        buy_price_per_gram=Decimal(row["buy_price_per_gram"]),
        grams=Decimal(row["grams"]),
        price_source=row["price_source"],
        price_observed_at=parse_utc(row["price_observed_at"]),
        committed_at=parse_utc(row["committed_at"]),
        proposal_id=row["proposal_id"],
        sip_id=row["sip_id"],
        scheduled_date=date.fromisoformat(row["scheduled_date"]) if row["scheduled_date"] else None,
    )


def _ledger_row(conn, *, owner_user_id: str, proposal_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM ledger WHERE owner_user_id = ? AND proposal_id = ?",
        (owner_user_id, proposal_id),
    ).fetchone()


def confirm_purchase(
    services,
    caller: Caller,
    proposal_id: str,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    stored = _stored_response(services, intent, request_id, "purchase.confirm")
    if stored is not None:
        return apply_replay(stored.payload), True

    # Probe outside the write lock so a recovered provider can seed a fresh
    # observation for later quotes.  A probe failure never invalidates terms.
    provider_is_available = False
    with suppress(DomainError):
        probe = fetch_price(services, purpose="info", request_id=request_id, user_id=caller.user_id)
        provider_is_available = probe.price_source == "configured"
    try:
        with write_tx(services.connect) as conn:
            now = services.clock.now()
            stored = find_replay(conn, intent, now)
            if stored is not None:
                services.logger.emit(
                    "idempotent_replay",
                    request_id=request_id,
                    user_id=caller.user_id,
                    operation="purchase.confirm",
                    status=stored.http_status,
                    idempotency_key=intent.key_digest,
                )
                return apply_replay(stored.payload), True

            row = conn.execute(
                "SELECT * FROM proposals WHERE proposal_id = ? AND owner_user_id = ?",
                (proposal_id, caller.user_id),
            ).fetchone()
            if row is None:
                raise DomainError("not_found", "Proposal not found.", status=404)
            if row["kind"] != "purchase":
                raise DomainError(
                    "proposal_kind_mismatch", "This proposal is not a purchase.", status=409
                )
            services.logger.emit(
                "approval_received",
                request_id=request_id,
                user_id=caller.user_id,
                proposal_id=proposal_id,
                operation="purchase.confirm",
                idempotency_key=intent.key_digest,
            )
            if row["confirmed_at"] is not None:
                ledger_row = _ledger_row(
                    conn, owner_user_id=caller.user_id, proposal_id=proposal_id
                )
                if ledger_row is None:
                    raise DomainError("not_found", "Receipt not found.", status=404)
                receipt = _receipt_from_row(ledger_row)
                payload = receipt_dict(receipt)
                save_result(conn, intent, payload, now, http_status=201)
                return apply_replay(payload), True

            require_writes_allowed(conn)
            terms = terms_from_json(row["terms_json"])
            locked = check_locked_price(terms, now, provider_is_available=provider_is_available)

            # Reapply every invariant independently of stored values.
            checked_total = parse_amount(
                format(terms.total_inr, "f"),
                minimum=services.settings.min_purchase_inr,
                maximum=services.settings.max_purchase_inr,
            )
            recomputed = calculate_purchase(
                checked_total,
                terms.price.price_inr_per_gram,
                maximum=services.settings.max_purchase_inr,
            )
            if recomputed != terms.breakdown:
                raise DomainError(
                    "internal_terms_mismatch",
                    "Stored financial terms failed verification.",
                    status=500,
                )

            ledger_tx_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO ledger(
                    ledger_tx_id, owner_user_id, kind, total_inr, gold_value_inr, gst_inr,
                    buy_price_per_gram, grams, price_source, price_observed_at, committed_at,
                    proposal_id, sip_id, scheduled_date
                ) VALUES (?, ?, 'purchase', ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
                """,
                (
                    ledger_tx_id,
                    caller.user_id,
                    format(terms.breakdown.total_inr, ".2f"),
                    format(terms.breakdown.gold_value_inr, ".2f"),
                    format(terms.breakdown.gst_inr, ".2f"),
                    format(terms.breakdown.buy_price_per_gram, ".2f"),
                    format(terms.breakdown.grams, ".4f"),
                    locked.price_source,
                    utc_now_iso(locked.observed_at),
                    utc_now_iso(now),
                    proposal_id,
                ),
            )
            conn.execute(
                "UPDATE proposals SET confirmed_at = ? WHERE proposal_id = ?",
                (utc_now_iso(now), proposal_id),
            )
            from ..infra.audit import record

            record(
                conn,
                event_type="purchase_committed",
                request_id=request_id,
                user_id=caller.user_id,
                occurred_at=now,
                fields={
                    "proposal_id": proposal_id,
                    "ledger_tx_id": ledger_tx_id,
                    **terms.breakdown.as_strings(),
                    "price_source": locked.price_source,
                    "price_inr_per_gram": format(terms.breakdown.buy_price_per_gram, ".2f"),
                    "price_observed_at": utc_now_iso(locked.observed_at),
                    "price_stale": locked.price_stale,
                    "status": "committed",
                    "idempotency_key": intent.key_digest,
                },
            )
            receipt = Receipt(
                ledger_tx_id=ledger_tx_id,
                kind="purchase",
                total_inr=terms.breakdown.total_inr,
                gold_value_inr=terms.breakdown.gold_value_inr,
                gst_inr=terms.breakdown.gst_inr,
                buy_price_per_gram=terms.breakdown.buy_price_per_gram,
                grams=terms.breakdown.grams,
                price_source=locked.price_source,
                price_observed_at=locked.observed_at,
                committed_at=now,
                proposal_id=proposal_id,
            )
            payload = receipt_dict(receipt)
            save_result(conn, intent, payload, now, http_status=201)
    except sqlite3.IntegrityError:
        conn = services.connect()
        try:
            ledger_row = _ledger_row(conn, owner_user_id=caller.user_id, proposal_id=proposal_id)
        finally:
            conn.close()
        if ledger_row is None:
            raise
        receipt = _receipt_from_row(ledger_row)
        payload = receipt_dict(receipt)
        with write_tx(services.connect) as conn:
            save_result(conn, intent, payload, now, http_status=201)
        return apply_replay(payload), True

    services.logger.emit(
        "purchase_committed",
        request_id=request_id,
        user_id=caller.user_id,
        proposal_id=proposal_id,
        ledger_tx_id=receipt.ledger_tx_id,
        price_source=receipt.price_source,
        price_inr_per_gram=format(receipt.buy_price_per_gram, ".2f"),
        status="committed",
    )
    return payload, False


def list_ledger(services, caller: Caller, *, limit: int, offset: int) -> Page:
    conn = services.connect()
    try:
        rows = conn.execute(
            """
            SELECT * FROM ledger WHERE owner_user_id = ?
            ORDER BY committed_at DESC, ledger_tx_id DESC
            LIMIT ? OFFSET ?
            """,
            (caller.user_id, limit + 1, offset),
        ).fetchall()
    finally:
        conn.close()
    has_more = len(rows) > limit
    receipts = tuple(_receipt_from_row(row) for row in rows[:limit])
    return Page(items=receipts, limit=limit, offset=offset, has_more=has_more)

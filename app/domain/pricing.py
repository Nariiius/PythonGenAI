"""Price freshness, last-known-good cache and quote locks."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from ..infra.prices import PriceUnavailable
from .clock import parse_utc, utc_now_iso
from .guards import price_outage
from .money import parse_rate
from .types import DomainError, PriceSnapshot, PurchaseTerms, QuoteExpired


def provider_available(services) -> bool:
    if services.settings.simulate_price_outage:
        return False
    conn = services.connect()
    try:
        return not price_outage(conn)
    finally:
        conn.close()


def _save_observation(services, rate: Decimal, observed_at: datetime) -> None:
    from ..infra.db import write_tx

    stamp = utc_now_iso(observed_at)
    with write_tx(services.connect) as conn:
        conn.execute(
            """
            INSERT INTO price_cache(slot, price_inr_per_gram, observed_at)
            VALUES (1, ?, ?)
            ON CONFLICT(slot) DO UPDATE SET
                price_inr_per_gram = excluded.price_inr_per_gram,
                observed_at = excluded.observed_at
            WHERE excluded.observed_at > price_cache.observed_at
            """,
            (format(rate, ".2f"), stamp),
        )


def _read_cache(services) -> tuple[Decimal, datetime] | None:
    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT price_inr_per_gram, observed_at FROM price_cache WHERE slot = 1"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    try:
        return parse_rate(row["price_inr_per_gram"]), parse_utc(row["observed_at"])
    except (DomainError, ValueError):
        return None


def fetch_price(
    services,
    *,
    purpose: Literal["info", "transaction"],
    request_id: str = "internal",
) -> PriceSnapshot:
    now = services.clock.now()
    available = provider_available(services)
    if available and services.price_provider is not None:
        try:
            raw = services.price_provider.get_buy_rate(services.settings.price_timeout_seconds)
            rate = parse_rate(raw)
            _save_observation(services, rate, now)
            snapshot = PriceSnapshot(
                status="available",
                price_inr_per_gram=rate,
                observed_at=now,
                price_source="configured",
                price_stale=False,
            )
            services.logger.emit(
                "price_selected",
                request_id=request_id,
                user_id=None,
                price_source=snapshot.price_source,
                price_inr_per_gram=format(rate, ".2f"),
                price_stale=False,
            )
            return snapshot
        except (PriceUnavailable, DomainError):
            available = False

    cached = _read_cache(services)
    if cached is not None:
        rate, observed_at = cached
        age = (now - observed_at).total_seconds()
        if age < 0:
            cached = None
        elif age < services.settings.price_ttl_seconds:
            snapshot = PriceSnapshot(
                status="available",
                price_inr_per_gram=rate,
                observed_at=observed_at,
                price_source="cache_within_lock",
                price_stale=False,
            )
            services.logger.emit(
                "price_selected",
                request_id=request_id,
                user_id=None,
                price_source=snapshot.price_source,
                price_inr_per_gram=format(rate, ".2f"),
                price_stale=False,
            )
            return snapshot
        elif purpose == "info":
            snapshot = PriceSnapshot(
                status="available",
                price_inr_per_gram=rate,
                observed_at=observed_at,
                price_source="cache_stale",
                price_stale=True,
            )
            services.logger.emit(
                "price_selected",
                request_id=request_id,
                user_id=None,
                price_source=snapshot.price_source,
                price_inr_per_gram=format(rate, ".2f"),
                price_stale=True,
            )
            return snapshot

    if purpose == "info":
        services.logger.emit(
            "price_unavailable",
            request_id=request_id,
            user_id=None,
            status="unavailable",
            error_code="price_unavailable",
        )
        return PriceSnapshot(
            status="unavailable",
            price_inr_per_gram=None,
            observed_at=None,
            price_source="unavailable",
            price_stale=True,
        )
    services.logger.emit(
        "price_unavailable",
        request_id=request_id,
        user_id=None,
        status="blocked",
        error_code="price_unavailable",
    )
    raise PriceUnavailable()


def check_locked_price(
    terms: PurchaseTerms, now: datetime, *, provider_is_available: bool
) -> PriceSnapshot:
    snapshot = terms.price
    if not snapshot.usable or snapshot.observed_at is None:
        raise PriceUnavailable()
    if snapshot.observed_at > now:
        raise PriceUnavailable()
    expired = now >= terms.expires_at
    age = (now - snapshot.observed_at).total_seconds()
    if expired or age >= 300:
        if provider_is_available:
            raise QuoteExpired()
        raise PriceUnavailable()
    source = snapshot.price_source
    if not provider_is_available and source == "configured":
        source = "cache_within_lock"
    return PriceSnapshot(
        status="available",
        price_inr_per_gram=snapshot.price_inr_per_gram,
        observed_at=snapshot.observed_at,
        price_source=source,
        price_stale=False,
    )


def lock_expiry(observed_at: datetime, ttl_seconds: int) -> datetime:
    return observed_at + timedelta(seconds=ttl_seconds)

from datetime import UTC, datetime, timedelta

import pytest

from app.domain.clock import FixedClock
from app.domain.pricing import check_locked_price, fetch_price
from app.domain.types import PriceSnapshot, PurchaseTerms, QuoteExpired
from app.infra.db import write_tx
from app.infra.prices import FakePriceProvider, PriceUnavailable
from app.services import build_services


def _clock() -> FixedClock:
    return FixedClock(datetime(2027, 1, 1, 12, 0, tzinfo=UTC))


def _set_flag(services, value: bool) -> None:
    with write_tx(services.connect) as conn:
        conn.execute(
            "UPDATE settings SET value=?, version=version+1 WHERE name='simulated_price_outage'",
            ("true" if value else "false",),
        )


def test_fresh_provider_observation_is_cached(settings):
    clock = _clock()
    provider = FakePriceProvider("7768.00")
    services = build_services(settings, clock=clock, price_provider=provider)
    snapshot = fetch_price(services, purpose="transaction")
    assert snapshot.price_source == "configured"
    assert snapshot.price_inr_per_gram == 7768
    assert provider.calls == 1
    conn = services.connect()
    try:
        row = conn.execute("SELECT price_inr_per_gram FROM price_cache WHERE slot=1").fetchone()
    finally:
        conn.close()
    assert row["price_inr_per_gram"] == "7768.00"


def test_outage_uses_fresh_cache_then_expires(settings):
    clock = _clock()
    provider = FakePriceProvider("7768.00")
    services = build_services(settings, clock=clock, price_provider=provider)
    fetch_price(services, purpose="transaction")

    provider.failing = True
    _set_flag(services, True)

    clock.advance(seconds=299)
    info = fetch_price(services, purpose="info")
    assert info.price_source == "cache_within_lock"
    assert info.price_stale is False
    transaction = fetch_price(services, purpose="transaction")
    assert transaction.price_source == "cache_within_lock"

    clock.advance(seconds=1)  # exactly 300 seconds old
    stale = fetch_price(services, purpose="info")
    assert stale.price_source == "cache_stale"
    assert stale.price_stale is True
    with pytest.raises(PriceUnavailable):
        fetch_price(services, purpose="transaction")


def test_outage_without_cache_answers_qualitatively(settings):
    clock = _clock()
    provider = FakePriceProvider(failing=True)
    services = build_services(settings, clock=clock, price_provider=provider)
    _set_flag(services, True)
    info = fetch_price(services, purpose="info")
    assert info.status == "unavailable"
    assert info.price_inr_per_gram is None
    assert info.price_stale is True
    with pytest.raises(PriceUnavailable):
        fetch_price(services, purpose="transaction")


def test_recovery_replaces_cache_with_new_timestamp(settings):
    clock = _clock()
    provider = FakePriceProvider("7768.00")
    services = build_services(settings, clock=clock, price_provider=provider)
    first = fetch_price(services, purpose="transaction")
    provider.failing = True
    _set_flag(services, True)
    clock.advance(seconds=60)
    cached = fetch_price(services, purpose="transaction")
    assert cached.observed_at == first.observed_at

    provider.failing = False
    _set_flag(services, False)
    clock.advance(seconds=60)
    recovered = fetch_price(services, purpose="transaction")
    assert recovered.price_source == "configured"
    assert recovered.observed_at == clock.now()


def _terms(clock: FixedClock, source: str = "configured") -> PurchaseTerms:
    from decimal import Decimal

    from app.domain.money import calculate_purchase

    now = clock.now()
    rate = Decimal("7768.00")
    return PurchaseTerms(
        total_inr=Decimal("10.00"),
        breakdown=calculate_purchase(Decimal("10.00"), rate, maximum=Decimal("200000.00")),
        price=PriceSnapshot(
            status="available",
            price_inr_per_gram=rate,
            observed_at=now,
            price_source=source,
            price_stale=False,
        ),
        created_at=now,
        expires_at=now + timedelta(seconds=300),
    )


def test_locked_quote_expires_at_exactly_300_seconds():
    clock = _clock()
    terms = _terms(clock)
    clock.advance(seconds=299)
    locked = check_locked_price(terms, clock.now(), provider_is_available=True)
    assert locked.price_source == "configured"
    clock.advance(seconds=1)
    with pytest.raises(QuoteExpired):
        check_locked_price(terms, clock.now(), provider_is_available=True)
    with pytest.raises(PriceUnavailable):
        check_locked_price(terms, clock.now(), provider_is_available=False)


def test_fallback_lock_keeps_cache_label_after_recovery():
    clock = _clock()
    terms = _terms(clock, source="cache_within_lock")
    clock.advance(seconds=10)
    locked = check_locked_price(terms, clock.now(), provider_is_available=True)
    assert locked.price_source == "cache_within_lock"
    locked_during_outage = check_locked_price(terms, clock.now(), provider_is_available=False)
    assert locked_during_outage.price_source == "cache_within_lock"


@pytest.mark.parametrize("kind", ["purchase", "sip"])
def test_financial_write_checks_freshness_after_lock(client, buyer_a, services, monkeypatch, kind):
    from contextlib import contextmanager
    from datetime import date

    from app.domain import purchases, sips

    services.clock = _clock()
    services.settings.price_ttl_seconds = 5
    body = {"total_inr": "500"}
    if kind == "sip":
        body["frequency"] = "daily"
    resource = "/sips" if kind == "sip" else "/purchases"
    draft = client.post(resource + "/preview", headers=buyer_a, json=body).json()
    confirmation = {"proposal_id": draft["proposal_id"]}
    if kind == "sip":
        sip = client.post(resource, headers=buyer_a, json=confirmation).json()
    else:
        other = client.post(resource + "/preview", headers=buyer_a, json={"total_inr": "200"})
        approved = {"proposal_id": other.json()["proposal_id"]}
        assert client.post(resource, headers=buyer_a, json=approved).status_code == 201

    @contextmanager
    def delayed_lock(connect):
        with write_tx(connect) as conn:
            services.clock.advance(seconds=5)
            yield conn

    monkeypatch.setattr(sips if kind == "sip" else purchases, "write_tx", delayed_lock)
    if kind == "sip":
        slot = date.fromisoformat(sip["next_run_date"])
        with pytest.raises(PriceUnavailable):
            sips.execute_slot(services, sip["sip_id"], slot)
        current = client.get(f"/sips/{sip['sip_id']}", headers=buyer_a).json()
        assert current["next_run_date"] == sip["next_run_date"]
        assert current["updated_at"] == sip["updated_at"]
    else:
        blocked = client.post(resource, headers=buyer_a, json=confirmation)
        assert blocked.status_code == 409
        assert blocked.json()["error"]["code"] == "quote_expired"
        assert client.post(resource, headers=buyer_a, json=approved).status_code == 200
    with services.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == (kind == "purchase")


def test_headerless_preview_stops_replaying_at_quote_expiry(client, buyer_a, services):
    services.clock = _clock()
    services.settings.price_ttl_seconds = 5
    body = {"total_inr": "500"}
    first = client.post("/purchases/preview", headers=buyer_a, json=body)
    assert first.status_code == 201
    services.clock.advance(seconds=5)
    replacement = client.post("/purchases/preview", headers=buyer_a, json=body)
    assert replacement.status_code == 201
    assert replacement.json()["proposal_id"] != first.json()["proposal_id"]
    _set_flag(services, True)
    services.clock.advance(seconds=4)
    cached = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": "600"})
    assert cached.json()["price"]["price_source"] == "cache_within_lock"
    services.clock.advance(seconds=1)
    expired = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": "600"})
    assert expired.status_code == 503


def test_keyed_preview_preserves_expired_original(client, buyer_a, services):
    services.clock = _clock()
    headers = {**buyer_a, "Idempotency-Key": "historical-quote"}
    body = {"total_inr": "500"}
    first = client.post("/purchases/preview", headers=headers, json=body)
    services.clock.advance(seconds=301)
    replay = client.post("/purchases/preview", headers=headers, json=body)
    assert replay.status_code == 200
    assert replay.json()["proposal_id"] == first.json()["proposal_id"]

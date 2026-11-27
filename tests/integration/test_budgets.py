from datetime import UTC, datetime

from app.domain.types import Caller
from app.infra.budgets import take_budget


def _caller(services, role="buyer"):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role=? LIMIT 1", (role,)).fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def test_caller_and_global_limits_are_reserved_atomically(services):
    now = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    caller = _caller(services)
    accepted = take_budget(
        services,
        caller,
        bucket="chat",
        now=now,
        caller_limit=2,
        global_limit=3,
        window_seconds=60,
    )
    assert accepted.allowed is True
    assert accepted.remaining == 1
    assert (
        take_budget(
            services,
            caller,
            bucket="chat",
            now=now,
            caller_limit=2,
            global_limit=3,
            window_seconds=60,
        ).allowed
        is True
    )
    denied = take_budget(
        services,
        caller,
        bucket="chat",
        now=now,
        caller_limit=2,
        global_limit=3,
        window_seconds=60,
    )
    assert denied.allowed is False
    assert denied.retry_after_seconds > 0


def test_budget_window_resets_and_global_scope_is_shared(services):
    now = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    first = _caller(services)
    second = _caller(services, "operator")
    options = {"bucket": "live", "caller_limit": 2, "global_limit": 1, "window_seconds": 60}
    assert take_budget(services, first, now=now, **options).allowed
    assert not take_budget(services, second, now=now, **options).allowed
    later = datetime(2026, 11, 27, 12, 1, tzinfo=UTC)
    assert take_budget(services, second, now=later, **options).allowed

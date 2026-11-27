import pytest

from app.domain.idempotency import build_intent
from app.domain.types import Caller, DomainError
from app.infra.support import open_ticket
from app.infra.support_resolution import resolve_ticket


def _caller(services, role):
    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE role=? ORDER BY user_id LIMIT 1", (role,)
        ).fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def _intent(services, caller, operation, key, payload):
    return build_intent(
        caller, operation, key, payload, f"{operation}:{key}", secret=services.secret
    )


def test_operator_resolution_is_audited_and_cannot_be_changed(services):
    caller = _caller(services, "buyer")
    operator = _caller(services, "operator")
    body = {"category": "account", "turn_id": None}
    created, _ = open_ticket(
        services,
        caller,
        body["category"],
        None,
        _intent(services, caller, "support.open_ticket", "support-open-2", body),
        request_id="req-open-2",
    )
    resolve_body = {"ticket_id": created["ticket_id"], "resolution": "answered"}
    resolution_intent = _intent(
        services, operator, "support.resolve_ticket", "support-resolve-1", resolve_body
    )

    resolved, replayed = resolve_ticket(
        services,
        operator,
        created["ticket_id"],
        "answered",
        resolution_intent,
        request_id="req-resolve",
    )
    repeated, was_replayed = resolve_ticket(
        services,
        operator,
        created["ticket_id"],
        "answered",
        resolution_intent,
        request_id="req-resolve",
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolution"] == "answered"
    assert resolved["owner_user_id"] == caller.user_id
    assert replayed is False and was_replayed is True
    assert repeated["ticket_id"] == created["ticket_id"]

    changed = _intent(
        services,
        operator,
        "support.resolve_ticket",
        "support-resolve-2",
        {"ticket_id": created["ticket_id"], "resolution": "closed"},
    )
    with pytest.raises(DomainError) as exc:
        resolve_ticket(
            services,
            operator,
            created["ticket_id"],
            "closed",
            changed,
            request_id="req-resolve-2",
        )
    assert exc.value.code == "ticket_resolved"

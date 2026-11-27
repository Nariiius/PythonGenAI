import pytest

from app.domain.idempotency import build_intent
from app.domain.types import Caller, DomainError
from app.infra.support import get_ticket, open_ticket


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


def test_open_ticket_is_owned_safe_and_idempotent(client, buyer_a, services):
    turn = client.post(
        "/chat", headers=buyer_a, json={"message": "Is gold a good investment?"}
    ).json()
    caller = _caller(services, "buyer")
    conn = services.connect()
    try:
        other = conn.execute(
            "SELECT user_id,tenant_id,role FROM users WHERE role='buyer' AND user_id<>? LIMIT 1",
            (caller.user_id,),
        ).fetchone()
    finally:
        conn.close()
    foreign = Caller(other["user_id"], other["tenant_id"], other["role"])
    request = {"category": "question", "turn_id": turn["turn_id"]}
    intent = _intent(services, caller, "support.open_ticket", "support-open-1", request)

    ticket, replayed = open_ticket(
        services, caller, request["category"], request["turn_id"], intent, request_id="req-open"
    )
    replay, was_replayed = open_ticket(
        services, caller, request["category"], request["turn_id"], intent, request_id="req-open"
    )

    assert ticket["status"] == "pending"
    assert ticket["summary_code"] == "question_gold_qa_answered"
    assert replayed is False and was_replayed is True
    assert replay["ticket_id"] == ticket["ticket_id"]
    assert "Is gold a good investment?" not in ticket["summary_code"]
    assert get_ticket(services, caller, ticket["ticket_id"])["ticket_id"] == ticket["ticket_id"]
    with pytest.raises(DomainError) as exc:
        get_ticket(services, foreign, ticket["ticket_id"])
    assert exc.value.status == 404

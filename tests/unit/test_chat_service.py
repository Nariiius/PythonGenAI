from app.agent.service import chat_turn
from app.domain.idempotency import build_intent
from app.domain.types import Caller, DomainError


def test_chat_service_persists_and_replays_a_turn(services):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    caller = Caller(row["user_id"], row["tenant_id"], row["role"])
    payload = {"message": "book me a cab", "conversation_id": "default"}
    intent = build_intent(
        caller,
        "chat.turn",
        "turn-1",
        payload,
        "chat:default:book me a cab",
        secret=services.secret,
    )

    first, replayed = chat_turn(
        services, caller, "Book me a cab", None, intent, request_id="request-1"
    )
    second, replayed_again = chat_turn(
        services, caller, "Book me a cab", None, intent, request_id="request-2"
    )

    assert first["turn_id"] == second["turn_id"]
    assert replayed is False
    assert replayed_again is True
    conn = services.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 1
    finally:
        conn.close()


def test_chat_budget_refuses_new_turn_after_the_limit(services):
    services.settings.chat_rate_per_minute = 1
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    caller = Caller(row["user_id"], row["tenant_id"], row["role"])
    for key, text in (("budget-1", "book a cab"), ("budget-2", "gold")):
        request = {"message": text, "conversation_id": "default"}
        intent = build_intent(caller, "chat.turn", key, request, key, secret=services.secret)
        if key == "budget-1":
            chat_turn(services, caller, text, None, intent, request_id=key)
            continue
        try:
            chat_turn(services, caller, text, None, intent, request_id=key)
        except DomainError as exc:
            assert exc.status == 429
            assert exc.code == "rate_limited"
        else:
            raise AssertionError("chat budget did not reject the second fresh request")

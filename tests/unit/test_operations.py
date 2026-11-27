from app.domain.idempotency import build_intent
from app.domain.types import Caller
from app.infra.operations import set_write_pause


def _operator(services):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='operator' LIMIT 1").fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def _intent(services, operator, key, paused):
    return build_intent(
        operator,
        "operator.write_pause",
        key,
        {"paused": paused},
        f"write-pause:{paused}",
        secret=services.secret,
    )


def test_write_pause_is_versioned_audited_and_idempotent(services):
    operator = _operator(services)
    first, replayed = set_write_pause(
        services,
        operator,
        True,
        _intent(services, operator, "pause-once", True),
        request_id="req-pause",
    )
    replay, was_replayed = set_write_pause(
        services,
        operator,
        True,
        _intent(services, operator, "pause-once", True),
        request_id="req-pause-retry",
    )
    same, _ = set_write_pause(
        services,
        operator,
        True,
        _intent(services, operator, "pause-again", True),
        request_id="req-pause-again",
    )
    resumed, _ = set_write_pause(
        services,
        operator,
        False,
        _intent(services, operator, "pause-off", False),
        request_id="req-resume",
    )
    assert first == {"paused": True, "version": 2}
    assert replayed is False and was_replayed is True
    assert replay["version"] == 2 and same["version"] == 2
    assert resumed == {"paused": False, "version": 3}

    conn = services.connect()
    try:
        setting = conn.execute(
            "SELECT value,version FROM settings WHERE name='write_pause'"
        ).fetchone()
        audit = conn.execute(
            "SELECT COUNT(*) FROM audit_events WHERE event_type='financial_write_paused'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert tuple(setting) == ("false", 3)
    assert audit == 3

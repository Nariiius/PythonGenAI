"""Operator-controlled operational switches."""

from __future__ import annotations

from ..domain.clock import utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, find_replay, save_result
from ..domain.types import Caller, DomainError
from .db import write_tx


def set_write_pause(
    services,
    operator: Caller,
    paused: bool,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    if not isinstance(paused, bool):
        raise DomainError("invalid_write_pause", "paused must be a boolean.", status=422)
    now = services.clock.now()
    stamp = utc_now_iso(now)
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now) if intent.explicit else None
        if replay:
            return apply_replay(replay.payload), True
        row = conn.execute("SELECT value,version FROM settings WHERE name='write_pause'").fetchone()
        if row is None or row["value"] not in {"true", "false"}:
            raise DomainError(
                "write_pause_unavailable", "Write-pause setting is unavailable.", status=503
            )
        current = row["value"] == "true"
        version = int(row["version"])
        if current == paused and not intent.explicit:
            return {"paused": current, "version": version}, True
        if current != paused:
            version += 1
            conn.execute(
                "UPDATE settings SET value=?,version=?,updated_at=? WHERE name='write_pause'",
                ("true" if paused else "false", version, stamp),
            )
        payload = {"paused": paused, "version": version}
        if intent.explicit:
            save_result(conn, intent, payload, now)
        from .audit import record

        record(
            conn,
            event_type="financial_write_paused",
            request_id=request_id,
            user_id=operator.user_id,
            occurred_at=now,
            fields={"paused": paused, "version": version, "actor_user_id": operator.user_id},
        )
    services.logger.emit(
        "financial_write_paused",
        request_id=request_id,
        user_id=operator.user_id,
        actor_user_id=operator.user_id,
        paused=paused,
        version=version,
        status="paused" if paused else "resumed",
    )
    return payload, False

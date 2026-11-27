"""Operator-only support ticket resolution."""

from __future__ import annotations

from datetime import timedelta

from ..domain.clock import utc_now_iso
from ..domain.idempotency import ReplayIntent, apply_replay, find_replay, save_result
from ..domain.types import Caller, DomainError
from .db import write_tx
from .support import _ticket

_RESOLUTIONS = {"answered", "closed"}


def resolve_ticket(
    services,
    operator: Caller,
    ticket_id: str,
    resolution: str,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    if resolution not in _RESOLUTIONS:
        raise DomainError("invalid_resolution", "Choose answered or closed.", status=422)
    now = services.clock.now()
    stamp = utc_now_iso(now)
    with write_tx(services.connect) as conn:
        replay = find_replay(conn, intent, now)
        if replay:
            return apply_replay(replay.payload), True
        row = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id=?", (ticket_id,)
        ).fetchone()
        if row is None:
            raise DomainError("not_found", "Support ticket not found.", status=404)
        if row["status"] == "resolved":
            if row["resolution"] != resolution:
                raise DomainError(
                    "ticket_resolved", "This ticket already has a different resolution.", status=409
                )
        else:
            conn.execute(
                """UPDATE support_tickets SET status='resolved',resolution=?,resolved_at=?
                   WHERE ticket_id=? AND status='pending'""",
                (resolution, stamp, ticket_id),
            )
        updated = conn.execute(
            "SELECT * FROM support_tickets WHERE ticket_id=?", (ticket_id,)
        ).fetchone()
        payload = _ticket(updated, operator=True)
        save_result(conn, intent, payload, now, expires_at=now + timedelta(seconds=60))
        if row["status"] != "resolved":
            from .audit import record

            record(
                conn,
                event_type="support_resolved",
                request_id=request_id,
                user_id=row["owner_user_id"],
                occurred_at=now,
                fields={
                    "ticket_id": ticket_id,
                    "resolution": resolution,
                    "actor_user_id": operator.user_id,
                },
            )
    if row["status"] != "resolved":
        services.logger.emit(
            "support_resolved",
            request_id=request_id,
            user_id=row["owner_user_id"],
            actor_user_id=operator.user_id,
            ticket_id=ticket_id,
            resolution=resolution,
            status="resolved",
        )
    return payload, False

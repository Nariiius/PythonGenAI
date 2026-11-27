"""Append-only audit events and durable JSONL delivery.

The audit row and the business result commit in the same transaction.  Export
is a separate, retryable step: a crash after append and before marking the
outbox row causes a duplicate emission with the same stable event ID, which
the trace CLI deduplicates.
"""

from __future__ import annotations

import fcntl
import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..domain.clock import utc_now_iso
from .logging import ALLOWED_FIELDS

AUDIT_EXTRA_FIELDS = ALLOWED_FIELDS | {
    "kind",
    "total_inr",
    "gold_value_inr",
    "gst_inr",
    "grams",
    "frequency",
    "start_date",
    "next_run_date",
    "category",
    "resolution",
    "version",
    "message_safe",
    "source_ids",
    "model_mode",
    "language",
    "intent",
    "outcome",
}


def _payload(fields: dict[str, Any]) -> str:
    safe: dict[str, Any] = {}
    for key, value in fields.items():
        if key in AUDIT_EXTRA_FIELDS and value is not None:
            safe[key] = str(value) if not isinstance(value, int | float | bool | list) else value
    return json.dumps(safe, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def record(
    conn: sqlite3.Connection,
    *,
    event_type: str,
    request_id: str,
    user_id: str | None,
    occurred_at: datetime | str | None = None,
    fields: dict[str, Any] | None = None,
    event_id: str | None = None,
) -> str:
    if occurred_at is None:
        stamp = utc_now_iso(datetime.now(UTC))
    elif isinstance(occurred_at, datetime):
        stamp = utc_now_iso(occurred_at)
    else:
        stamp = occurred_at
    stable_id = event_id or str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO audit_events(event_id, occurred_at, user_id, request_id, event_type, payload_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (stable_id, stamp, user_id, request_id, event_type, _payload(fields or {})),
    )
    conn.execute(
        "INSERT INTO audit_outbox(event_id, exported_at) VALUES (?, NULL)",
        (stable_id,),
    )
    return stable_id


def drain_outbox(services: Any, limit: int = 100) -> int:
    """Export pending events under a cross-process file lock."""
    lock_path = Path(services.settings.resolved_secrets_dir) / "audit.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            conn = services.connect()
            try:
                rows = conn.execute(
                    """
                    SELECT e.event_id, e.occurred_at, e.user_id, e.request_id, e.event_type,
                           e.payload_json
                    FROM audit_outbox o
                    JOIN audit_events e ON e.event_id = o.event_id
                    WHERE o.exported_at IS NULL
                    ORDER BY e.occurred_at, e.event_id
                    LIMIT ?
                    """,
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
            finally:
                conn.close()
            if not rows:
                return 0
            for row in rows:
                payload = json.loads(row["payload_json"])
                services.logger.emit(
                    row["event_type"],
                    request_id=row["request_id"],
                    user_id=row["user_id"],
                    timestamp=row["occurred_at"],
                    event_id=row["event_id"],
                    **payload,
                )
            services.logger.fsync()
            from .db import write_tx

            with write_tx(services.connect) as conn:
                stamp = utc_now_iso(datetime.now(UTC))
                for row in rows:
                    conn.execute(
                        "UPDATE audit_outbox SET exported_at = ? WHERE event_id = ? AND exported_at IS NULL",
                        (stamp, row["event_id"]),
                    )
            return len(rows)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

"""Bounded expiry, retention and private-object cleanup jobs."""

from __future__ import annotations

from datetime import timedelta

from ..domain.clock import utc_now_iso
from ..domain.idempotency import erase_scope
from ..domain.types import DomainError
from .db import write_tx
from .document_retention import sweep_documents

# Older SIP preview records have no scope and their hashes cannot identify explicit keys.
# Keep those records so retries can still find the original preview after an upgrade.
_EXPIRED_REPLAY = """expires_at IS NOT NULL AND expires_at<=?
    AND (operation<>'sip.preview' OR scope_kind IS NOT NULL)"""


def sweep_expired(services, *, limit: int = 100, stale_upload_seconds: int = 300) -> dict:
    if not 1 <= limit <= 1000:
        raise DomainError("invalid_gc_limit", "GC limit must be between 1 and 1000.", status=422)
    if not 60 <= stale_upload_seconds <= 3600:
        raise DomainError(
            "invalid_gc_age", "Staging age must be between 60 and 3600 seconds.", status=422
        )
    now = services.clock.now()
    now_iso = utc_now_iso(now)
    stale_iso = utc_now_iso(now - timedelta(seconds=stale_upload_seconds))
    counts = {
        "conversations_expired": 0,
        "preferences_expired": 0,
        "replays_expired": 0,
        "budgets_expired": 0,
        **sweep_documents(
            services,
            now=now,
            limit=limit,
            stale_upload_seconds=stale_upload_seconds,
        ),
    }
    with write_tx(services.connect) as conn:
        conversations = conn.execute(
            "SELECT conversation_id FROM conversations WHERE expires_at<=? LIMIT ?",
            (now_iso, limit),
        ).fetchall()
        for row in conversations:
            erase_scope(conn, scope_kind="conversation", scope_id=row["conversation_id"])
            conn.execute(
                "DELETE FROM conversations WHERE conversation_id=?", (row["conversation_id"],)
            )
        counts["conversations_expired"] = len(conversations)

        preferences = conn.execute(
            "SELECT owner_user_id,key FROM preferences WHERE expires_at<=? LIMIT ?",
            (now_iso, limit),
        ).fetchall()
        for row in preferences:
            conn.execute(
                "DELETE FROM preferences WHERE owner_user_id=? AND key=?",
                (row["owner_user_id"], row["key"]),
            )
            erase_scope(
                conn,
                scope_kind="preference",
                scope_id=f"{row['owner_user_id']}:{row['key']}",
            )
        counts["preferences_expired"] = len(preferences)
        counts["replays_expired"] = conn.execute(
            f"""DELETE FROM idempotency_records WHERE rowid IN (
                   SELECT rowid FROM idempotency_records WHERE {_EXPIRED_REPLAY} LIMIT ?
               )""",
            (now_iso, limit),
        ).rowcount
        counts["budgets_expired"] = conn.execute(
            "DELETE FROM budgets WHERE rowid IN (SELECT rowid FROM budgets WHERE expires_at<=? LIMIT ?)",
            (now_iso, limit),
        ).rowcount

    conn = services.connect()
    try:
        remaining = conn.execute(
            f"""SELECT EXISTS(
                   SELECT 1 FROM conversations WHERE expires_at<=?
                   UNION ALL SELECT 1 FROM preferences WHERE expires_at<=?
                   UNION ALL SELECT 1 FROM idempotency_records WHERE {_EXPIRED_REPLAY}
                   UNION ALL SELECT 1 FROM budgets WHERE expires_at<=?
                   UNION ALL SELECT 1 FROM documents WHERE status='active' AND expires_at<=?
                   UNION ALL SELECT 1 FROM documents WHERE status='staging' AND created_at<=?
                   UNION ALL SELECT 1 FROM document_jobs WHERE state='cleanup'
               )""",
            (now_iso, now_iso, now_iso, now_iso, now_iso, stale_iso),
        ).fetchone()[0]
    finally:
        conn.close()
    counts["has_more"] = bool(remaining)
    return counts

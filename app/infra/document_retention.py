"""Document expiry, turn erasure and retryable encrypted-object cleanup."""

from __future__ import annotations

import json
from contextlib import suppress
from datetime import timedelta

from ..domain.clock import parse_utc, utc_now_iso
from ..domain.idempotency import erase_scope
from .db import write_tx
from .documents import document_lock

_MAINTENANCE_DIGEST = "maintenance-retention-v1"


def _erase_turn_replays(conn, owner_user_id: str, turn_ids: set[str]) -> None:
    if not turn_ids:
        return
    rows = conn.execute(
        """SELECT key_digest,response_json FROM idempotency_records
           WHERE owner_user_id=? AND operation='chat.turn' AND erased=0""",
        (owner_user_id,),
    ).fetchall()
    for row in rows:
        try:
            response = json.loads(row["response_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if response.get("turn_id") in turn_ids:
            conn.execute(
                """UPDATE idempotency_records SET erased=1,response_json=NULL
                   WHERE owner_user_id=? AND operation='chat.turn' AND key_digest=?""",
                (owner_user_id, row["key_digest"]),
            )


def _tombstone_document(conn, row, *, now_iso: str) -> None:
    document_id = row["document_id"]
    owner_user_id = row["owner_user_id"]
    turn_ids = {
        item["turn_id"]
        for item in conn.execute(
            "SELECT turn_id FROM turn_documents WHERE document_id=?", (document_id,)
        ).fetchall()
    }
    _erase_turn_replays(conn, owner_user_id, turn_ids)
    for turn_id in turn_ids:
        conn.execute(
            "DELETE FROM turns WHERE turn_id=? AND owner_user_id=?", (turn_id, owner_user_id)
        )
    conn.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
    conn.execute(
        "UPDATE documents SET status='deleted',deleted_at=? WHERE document_id=?",
        (now_iso, document_id),
    )
    conn.execute(
        """INSERT INTO document_jobs(document_id,state,request_digest,created_at)
           VALUES (?,'cleanup',?,?) ON CONFLICT(document_id) DO UPDATE SET
           state='cleanup',last_error_code=NULL""",
        (document_id, _MAINTENANCE_DIGEST, now_iso),
    )
    erase_scope(conn, scope_kind="document", scope_id=document_id)
    from .audit import record

    record(
        conn,
        event_type="document_deleted",
        request_id="maintenance-gc",
        user_id=owner_user_id,
        occurred_at=parse_utc(now_iso),
        fields={"document_id": document_id, "status": "expired"},
    )


def sweep_documents(services, *, now, limit: int = 100, stale_upload_seconds: int = 300) -> dict:
    now_iso = utc_now_iso(now)
    stale_iso = utc_now_iso(now - timedelta(seconds=stale_upload_seconds))
    counts = {"documents_tombstoned": 0, "objects_deleted": 0, "cleanup_retried": 0}
    with document_lock(services):
        conn = services.connect()
        try:
            rows = conn.execute(
                """SELECT d.document_id,d.owner_user_id,d.object_key,d.status,d.expires_at,
                          d.created_at,j.state AS job_state
                   FROM documents d LEFT JOIN document_jobs j USING(document_id)
                   WHERE (d.status='active' AND d.expires_at<=?)
                      OR (d.status='staging' AND d.created_at<=?
                          AND (j.state IS NULL OR j.state='staging'))
                      OR (d.status='deleted' AND j.state='cleanup')
                   ORDER BY d.expires_at,d.document_id LIMIT ?""",
                (now_iso, stale_iso, limit),
            ).fetchall()
        finally:
            conn.close()

        for row in rows:
            should_tombstone = (row["status"] == "active" and row["expires_at"] <= now_iso) or (
                row["status"] == "staging" and row["created_at"] <= stale_iso
            )
            if should_tombstone:
                with write_tx(services.connect) as conn:
                    current = conn.execute(
                        "SELECT * FROM documents WHERE document_id=?", (row["document_id"],)
                    ).fetchone()
                    if current is not None and current["status"] != "deleted":
                        _tombstone_document(conn, current, now_iso=now_iso)
                        counts["documents_tombstoned"] += 1
            try:
                services.objects.delete(row["object_key"])
            except Exception:
                with suppress(Exception), write_tx(services.connect) as conn:
                    conn.execute(
                        """UPDATE document_jobs SET attempts=attempts+1,
                           last_error_code='object_delete_failed' WHERE document_id=?""",
                        (row["document_id"],),
                    )
                counts["cleanup_retried"] += 1
            else:
                with write_tx(services.connect) as conn:
                    conn.execute(
                        "DELETE FROM document_jobs WHERE document_id=?", (row["document_id"],)
                    )
                counts["objects_deleted"] += 1

    return counts

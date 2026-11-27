"""Owner-scoped encrypted document upload with staged indexing."""

from __future__ import annotations

import fcntl
import json
import secrets
import time
import uuid
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

from ..domain.clock import utc_now_iso
from ..domain.idempotency import (
    ReplayIntent,
    StoredResponse,
    apply_replay,
    erase_scope,
    find_replay,
    save_result,
)
from ..domain.types import Caller, DomainError
from .db import read_tx, write_tx
from .document_crypto import decrypt_document, encrypt_document
from .embeddings import chunk_text, pack_vector

MAX_DOCUMENT_CHUNKS = 96


@contextmanager
def document_lock(services, *, timeout_seconds: float = 2.0):
    path = Path(services.settings.data_dir) / "document-mutations.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise DomainError(
                        "document_busy", "Document storage is busy; retry shortly.", status=503
                    ) from None
                time.sleep(0.025)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _document_payload(row) -> dict:
    return {
        "document_id": row["document_id"],
        "title": row["title"],
        "size_bytes": row["size_bytes"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "status": row["status"],
    }


def _validate_upload(services, title: str, text: str, synthetic: bool) -> bytes:
    if synthetic is not True:
        raise DomainError(
            "synthetic_document_required",
            "This demo accepts synthetic text documents only.",
            status=422,
        )
    if not isinstance(title, str) or not title.strip() or len(title) > 120:
        raise DomainError(
            "invalid_document_title", "Provide a title up to 120 characters.", status=422
        )
    if any(ord(character) < 32 and character not in "\t\n\r" for character in title):
        raise DomainError(
            "invalid_document_title", "The title contains unsupported characters.", status=422
        )
    if not isinstance(text, str) or not text.strip() or "\x00" in text:
        raise DomainError("invalid_document_text", "Document text must not be empty.", status=422)
    content = text.encode("utf-8")
    if len(content) > services.settings.document_max_bytes:
        raise DomainError(
            "document_too_large", "Document exceeds the upload size limit.", status=413
        )
    return content


def _upload_replay(conn, intent: ReplayIntent, now: datetime) -> StoredResponse | None:
    replay = find_replay(conn, intent, now)
    if (
        replay
        and not conn.execute(
            """SELECT 1 FROM documents WHERE document_id=? AND owner_user_id=?
           AND status='active' AND expires_at>?""",
            (replay.payload["document_id"], intent.owner_user_id, utc_now_iso(now)),
        ).fetchone()
    ):
        raise DomainError("replay_erased", "The original document is unavailable.", status=410)
    return replay


def upload_document(
    services,
    caller: Caller,
    title: str,
    text: str,
    synthetic: bool,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    with read_tx(services.connect) as conn:
        replay = _upload_replay(conn, intent, services.clock.now())
    if replay:
        return apply_replay(replay.payload), True

    content = _validate_upload(services, title, text, synthetic)
    safe_title = " ".join(title.split())
    document_id = str(uuid.uuid4())
    object_key = f"documents/{secrets.token_hex(24)}"
    key_version = 1
    try:
        chunks = chunk_text(
            text,
            getattr(services.embedder, "tokenizer", None),
            max_tokens=96,
            overlap=16,
            max_chunks=MAX_DOCUMENT_CHUNKS + 1,
        )
        if len(chunks) > MAX_DOCUMENT_CHUNKS:
            raise DomainError(
                "document_index_too_large",
                "The text exceeds the searchable document limit.",
                status=413,
            )
        if not chunks:
            raise DomainError(
                "invalid_document_text", "Document has no searchable text.", status=422
            )
        vectors = services.embedder.encode(chunks)
        if len(vectors) != len(chunks):
            raise ValueError("incorrect vector count")
        encoded_vectors = [
            pack_vector(vector, dimension=services.embedder.dimension) for vector in vectors
        ]
    except DomainError:
        raise
    except Exception as exc:
        raise DomainError(
            "embedding_failed", "Document indexing is unavailable.", status=503
        ) from exc

    with document_lock(services):
        with write_tx(services.connect) as conn:
            now = services.clock.now()
            now_iso = utc_now_iso(now)
            expires_at = utc_now_iso(now + timedelta(days=services.settings.retention_days))
            replay = _upload_replay(conn, intent, now)
            if replay:
                return apply_replay(replay.payload), True
            active_count = conn.execute(
                "SELECT COUNT(*) FROM documents WHERE owner_user_id=? AND status='active' AND expires_at>?",
                (caller.user_id, now_iso),
            ).fetchone()[0]
            if active_count >= services.settings.document_quota:
                raise DomainError(
                    "document_quota_reached", "Document storage limit reached.", status=409
                )
            conn.execute(
                """INSERT INTO documents(
                       document_id,owner_user_id,title,size_bytes,status,object_key,key_version,
                       created_at,expires_at,deleted_at
                   ) VALUES (?,?,?,?, 'staging', ?, ?, ?, ?, NULL)""",
                (
                    document_id,
                    caller.user_id,
                    safe_title,
                    len(content),
                    object_key,
                    key_version,
                    now_iso,
                    expires_at,
                ),
            )
            conn.execute(
                "INSERT INTO document_jobs(document_id,state,request_digest,created_at) VALUES (?,?,?,?)",
                (document_id, "staging", intent.request_digest, now_iso),
            )

        try:
            encrypted = encrypt_document(
                services.extras["document_key"],
                content,
                owner_user_id=caller.user_id,
                document_id=document_id,
                key_version=key_version,
            )
            services.objects.put(object_key, encrypted)
            with write_tx(services.connect) as conn:
                conn.executemany(
                    """INSERT INTO chunks(
                           source_id,document_id,ordinal,title,body,vector,embedding_version
                       ) VALUES (NULL,?,?,?,?,?,?)""",
                    [
                        (
                            document_id,
                            ordinal,
                            safe_title,
                            chunk,
                            encoded_vectors[ordinal],
                            services.embedder.version,
                        )
                        for ordinal, chunk in enumerate(chunks)
                    ],
                )
                conn.execute(
                    "UPDATE documents SET status='active' WHERE document_id=? AND owner_user_id=?",
                    (document_id, caller.user_id),
                )
                conn.execute("DELETE FROM document_jobs WHERE document_id=?", (document_id,))
                row = conn.execute(
                    "SELECT * FROM documents WHERE document_id=?", (document_id,)
                ).fetchone()
                payload = _document_payload(row)
                save_result(
                    conn,
                    replace(intent, scope_kind="document", scope_id=document_id),
                    payload,
                    now,
                    http_status=201,
                    expires_at=None if intent.explicit else now + timedelta(seconds=60),
                )
                from .audit import record

                record(
                    conn,
                    event_type="document_uploaded",
                    request_id=request_id,
                    user_id=caller.user_id,
                    occurred_at=now,
                    fields={"document_id": document_id, "status": "active"},
                )
        except Exception as exc:
            with suppress(Exception), write_tx(services.connect) as conn:
                conn.execute(
                    "UPDATE documents SET status='deleted',deleted_at=? WHERE document_id=?",
                    (now_iso, document_id),
                )
                conn.execute(
                    "UPDATE document_jobs SET state='cleanup',last_error_code='upload_failed' WHERE document_id=?",
                    (document_id,),
                )
            cleanup_ok = False
            with suppress(Exception):
                services.objects.delete(object_key)
                cleanup_ok = True
            if cleanup_ok:
                with suppress(Exception), write_tx(services.connect) as conn:
                    conn.execute("DELETE FROM document_jobs WHERE document_id=?", (document_id,))
            raise DomainError(
                "document_upload_failed", "Document could not be safely stored.", status=503
            ) from exc

    services.logger.emit(
        "document_uploaded",
        request_id=request_id,
        user_id=caller.user_id,
        document_id=document_id,
        status="active",
    )
    return {**payload, "idempotent_replay": False}, False


def list_documents(services, caller: Caller, *, limit: int, offset: int) -> dict:
    now_iso = utc_now_iso(services.clock.now())
    conn = services.connect()
    try:
        rows = conn.execute(
            """SELECT document_id,title,size_bytes,created_at,expires_at,status
               FROM documents WHERE owner_user_id=? AND status='active' AND expires_at>?
               ORDER BY created_at DESC,document_id DESC LIMIT ? OFFSET ?""",
            (caller.user_id, now_iso, limit + 1, offset),
        ).fetchall()
    finally:
        conn.close()
    has_more = len(rows) > limit
    return {
        "items": [_document_payload(row) for row in rows[:limit]],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
    }


def download_document(services, caller: Caller, document_id: str) -> tuple[dict, bytes]:
    now = services.clock.now()
    conn = services.connect()
    try:
        row = conn.execute(
            """SELECT * FROM documents WHERE document_id=? AND owner_user_id=?
               AND status='active' AND expires_at>?""",
            (document_id, caller.user_id, utc_now_iso(now)),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise DomainError("not_found", "Document not found.", status=404)
    try:
        encrypted = services.objects.get(row["object_key"])
        content = decrypt_document(
            services.extras["document_key"],
            encrypted,
            owner_user_id=caller.user_id,
            document_id=document_id,
            key_version=row["key_version"],
        )
    except Exception as exc:
        raise DomainError(
            "document_storage_unavailable",
            "Document content is temporarily unavailable.",
            status=503,
        ) from exc
    conn = services.connect()
    try:
        visible = conn.execute(
            """SELECT document_id,title,size_bytes,created_at,expires_at,status
               FROM documents WHERE document_id=? AND owner_user_id=?
               AND status='active' AND expires_at>?""",
            (document_id, caller.user_id, utc_now_iso(services.clock.now())),
        ).fetchone()
    finally:
        conn.close()
    if visible is None:
        raise DomainError("not_found", "Document not found.", status=404)
    return _document_payload(visible), content


def delete_document(
    services,
    caller: Caller,
    document_id: str,
    intent: ReplayIntent,
    *,
    request_id: str,
) -> tuple[dict, bool]:
    now = services.clock.now()
    now_iso = utc_now_iso(now)
    with document_lock(services):
        with write_tx(services.connect) as conn:
            replay = find_replay(conn, intent, now)
            if replay:
                return apply_replay(replay.payload), True
            row = conn.execute(
                """SELECT object_key FROM documents WHERE document_id=? AND owner_user_id=?
                   AND status='active' AND expires_at>?""",
                (document_id, caller.user_id, now_iso),
            ).fetchone()
            if row is None:
                raise DomainError("not_found", "Document not found.", status=404)
            object_key = row["object_key"]
            linked_turns = conn.execute(
                "SELECT turn_id FROM turn_documents WHERE document_id=?", (document_id,)
            ).fetchall()
            turn_ids = {item["turn_id"] for item in linked_turns}
            if turn_ids:
                replays = conn.execute(
                    """SELECT key_digest,response_json FROM idempotency_records
                       WHERE owner_user_id=? AND operation='chat.turn' AND erased=0""",
                    (caller.user_id,),
                ).fetchall()
                for item in replays:
                    response = json.loads(item["response_json"] or "{}")
                    if response.get("turn_id") in turn_ids:
                        conn.execute(
                            """UPDATE idempotency_records SET erased=1,response_json=NULL
                               WHERE owner_user_id=? AND operation='chat.turn' AND key_digest=?""",
                            (caller.user_id, item["key_digest"]),
                        )
                for turn_id in turn_ids:
                    conn.execute(
                        "DELETE FROM turns WHERE turn_id=? AND owner_user_id=?",
                        (turn_id, caller.user_id),
                    )
            conn.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
            conn.execute(
                "UPDATE documents SET status='deleted',deleted_at=? WHERE document_id=?",
                (now_iso, document_id),
            )
            conn.execute(
                """INSERT INTO document_jobs(document_id,state,request_digest,created_at)
                   VALUES (?,'cleanup',?,?) ON CONFLICT(document_id) DO UPDATE SET
                   state='cleanup',request_digest=excluded.request_digest,
                   last_error_code=NULL""",
                (document_id, intent.request_digest, now_iso),
            )
            erase_scope(conn, scope_kind="document", scope_id=document_id)
            pending_payload = {
                "document_id": document_id,
                "deleted": True,
                "cleanup_pending": True,
            }
            save_result(
                conn,
                intent,
                pending_payload,
                now,
                expires_at=None if intent.explicit else now + timedelta(seconds=60),
            )
            from .audit import record

            record(
                conn,
                event_type="document_deleted",
                request_id=request_id,
                user_id=caller.user_id,
                occurred_at=now,
                fields={"document_id": document_id, "status": "deleted"},
            )

        try:
            services.objects.delete(object_key)
        except Exception:
            with suppress(Exception), write_tx(services.connect) as conn:
                conn.execute(
                    """UPDATE document_jobs SET attempts=attempts+1,
                       last_error_code='object_delete_failed' WHERE document_id=?""",
                    (document_id,),
                )
            payload = pending_payload
        else:
            payload = {**pending_payload, "cleanup_pending": False}
            with write_tx(services.connect) as conn:
                conn.execute("DELETE FROM document_jobs WHERE document_id=?", (document_id,))
                conn.execute(
                    """UPDATE idempotency_records SET response_json=?
                       WHERE owner_user_id=? AND operation=? AND key_digest=? AND erased=0""",
                    (
                        json.dumps(
                            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                        ),
                        intent.owner_user_id,
                        intent.operation,
                        intent.key_digest,
                    ),
                )
    services.logger.emit(
        "document_deleted",
        request_id=request_id,
        user_id=caller.user_id,
        document_id=document_id,
        status="cleanup_pending" if payload["cleanup_pending"] else "deleted",
    )
    return {**payload, "idempotent_replay": False}, False

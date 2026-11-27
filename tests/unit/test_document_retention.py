from datetime import UTC, datetime, timedelta

from app.domain.clock import FixedClock, utc_now_iso
from app.infra.db import write_tx
from app.infra.document_retention import sweep_documents


def _expire(services, document_id):
    with write_tx(services.connect) as conn:
        conn.execute(
            "UPDATE documents SET expires_at=? WHERE document_id=?",
            (utc_now_iso(services.clock.now() - timedelta(seconds=1)), document_id),
        )


def test_expiry_removes_document_turn_search_data_and_replay(client, buyer_a, services):
    now = datetime(2027, 1, 1, tzinfo=UTC)
    services.clock = FixedClock(now)
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={
            "title": "Expiring notes",
            "text": "Aurora retention fee is 17 rupees per gram.",
            "synthetic": True,
        },
    ).json()
    document_id = uploaded["document_id"]
    key = "retention-chat-1"
    question = "What do my uploaded notes say about aurora retention fee?"
    answer = client.post(
        "/chat",
        headers={**buyer_a, "Idempotency-Key": key},
        json={"message": question},
    ).json()
    _expire(services, document_id)

    result = sweep_documents(services, now=now, limit=10)
    assert result == {"documents_tombstoned": 1, "objects_deleted": 1, "cleanup_retried": 0}

    conn = services.connect()
    try:
        status = conn.execute(
            "SELECT status FROM documents WHERE document_id=?", (document_id,)
        ).fetchone()["status"]
        turn = conn.execute("SELECT 1 FROM turns WHERE turn_id=?", (answer["turn_id"],)).fetchone()
        chunks = conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE document_id=?", (document_id,)
        ).fetchone()[0]
        replay = conn.execute(
            """SELECT erased,response_json FROM idempotency_records
               WHERE operation='chat.turn' AND erased=1 LIMIT 1"""
        ).fetchone()
    finally:
        conn.close()
    assert status == "deleted" and turn is None and chunks == 0
    assert replay["response_json"] is None
    repeated = client.post(
        "/chat", headers={**buyer_a, "Idempotency-Key": key}, json={"message": question}
    )
    assert repeated.status_code == 410


def test_failed_object_cleanup_is_tombstoned_and_retried(client, buyer_a, services, monkeypatch):
    now = datetime(2027, 1, 1, tzinfo=UTC)
    services.clock = FixedClock(now)
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Retry notes", "text": "Searchable aurora content.", "synthetic": True},
    ).json()
    document_id = uploaded["document_id"]
    _expire(services, document_id)
    delete = services.objects.delete

    def fail(_key):
        raise OSError("object store unavailable")

    monkeypatch.setattr(services.objects, "delete", fail)
    first = sweep_documents(services, now=now, limit=10)
    assert first["documents_tombstoned"] == 1
    assert first["cleanup_retried"] == 1
    conn = services.connect()
    try:
        job = conn.execute(
            "SELECT state,attempts FROM document_jobs WHERE document_id=?", (document_id,)
        ).fetchone()
        chunks = conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE document_id=?", (document_id,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert tuple(job) == ("cleanup", 1)
    assert chunks == 0

    monkeypatch.setattr(services.objects, "delete", delete)
    second = sweep_documents(services, now=now, limit=10)
    assert second == {"documents_tombstoned": 0, "objects_deleted": 1, "cleanup_retried": 0}


def test_stale_staging_upload_is_tombstoned_and_cleaned(client, buyer_a, services):
    now = datetime(2027, 1, 1, tzinfo=UTC)
    services.clock = FixedClock(now)
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Interrupted upload", "text": "Staged private text.", "synthetic": True},
    ).json()
    old = utc_now_iso(now - timedelta(minutes=10))
    with write_tx(services.connect) as conn:
        conn.execute(
            "UPDATE documents SET status='staging',created_at=? WHERE document_id=?",
            (old, uploaded["document_id"]),
        )
        conn.execute(
            """INSERT INTO document_jobs(document_id,state,request_digest,created_at)
               VALUES (?,'staging',?,?)""",
            (uploaded["document_id"], "interrupted-upload", old),
        )

    result = sweep_documents(services, now=now, stale_upload_seconds=300, limit=10)
    assert result["documents_tombstoned"] == 1
    assert result["objects_deleted"] == 1
    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT status FROM documents WHERE document_id=?", (uploaded["document_id"],)
        ).fetchone()
        job = conn.execute(
            "SELECT 1 FROM document_jobs WHERE document_id=?", (uploaded["document_id"],)
        ).fetchone()
    finally:
        conn.close()
    assert row["status"] == "deleted" and job is None

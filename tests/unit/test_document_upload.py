import pytest

from app.domain.idempotency import build_intent
from app.domain.types import Caller, DomainError
from app.infra.document_crypto import decrypt_document
from app.infra.documents import upload_document


def _caller(services):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def _intent(services, caller, key, title, text):
    payload = {"title": title, "text": text, "synthetic": True}
    return build_intent(
        caller,
        "document.upload",
        key,
        payload,
        f"document.upload:{title}:{text}",
        secret=services.secret,
    )


def test_upload_encrypts_original_and_indexes_owned_text(services):
    caller = _caller(services)
    text = "Synthetic gold account overview with pricing and fees."
    payload, replayed = upload_document(
        services,
        caller,
        "Gold overview",
        text,
        True,
        _intent(services, caller, "upload-1", "Gold overview", text),
        request_id="req-upload",
    )

    assert not replayed and payload["status"] == "active"
    conn = services.connect()
    try:
        document = conn.execute(
            "SELECT * FROM documents WHERE document_id=?", (payload["document_id"],)
        ).fetchone()
        chunk = conn.execute(
            "SELECT * FROM chunks WHERE document_id=?", (payload["document_id"],)
        ).fetchone()
        assert conn.execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'pricing'").fetchone()[0] == 1
    finally:
        conn.close()
    encrypted = services.objects.get(document["object_key"])
    assert text.encode() not in encrypted
    assert decrypt_document(
        services.extras["document_key"],
        encrypted,
        owner_user_id=caller.user_id,
        document_id=payload["document_id"],
    ) == text.encode()
    assert chunk["embedding_version"] == services.embedder.version
    assert len(chunk["vector"]) == services.embedder.dimension * 4


def test_upload_replays_original_and_enforces_quota(services):
    caller = _caller(services)
    services.settings.document_quota = 1
    text = "Synthetic storage policy"
    intent = _intent(services, caller, "upload-replay", "Policy", text)
    first, replayed = upload_document(
        services, caller, "Policy", text, True, intent, request_id="req-first"
    )
    replay, was_replayed = upload_document(
        services, caller, "Policy", text, True, intent, request_id="req-replay"
    )
    assert not replayed and was_replayed
    assert replay["document_id"] == first["document_id"]

    changed = _intent(services, caller, "upload-replay", "Other", "Different text")
    with pytest.raises(DomainError) as mismatch:
        upload_document(
            services, caller, "Other", "Different text", True, changed, request_id="req-changed"
        )
    assert mismatch.value.code == "idempotency_mismatch"

    second = _intent(services, caller, "upload-second", "Second", "Another synthetic document")
    with pytest.raises(DomainError) as quota:
        upload_document(
            services,
            caller,
            "Second",
            "Another synthetic document",
            True,
            second,
            request_id="req-quota",
        )
    assert quota.value.code == "document_quota_reached"


def test_upload_rejects_non_synthetic_and_oversized_content(services):
    caller = _caller(services)
    intent = _intent(services, caller, "upload-invalid", "Test", "synthetic text")
    with pytest.raises(DomainError) as rejected:
        upload_document(
            services, caller, "Test", "synthetic text", False, intent, request_id="req-non-synthetic"
        )
    assert rejected.value.code == "synthetic_document_required"

    services.settings.document_max_bytes = 2
    with pytest.raises(DomainError) as oversized:
        upload_document(
            services, caller, "Test", "too large", True, intent, request_id="req-oversized"
        )
    assert oversized.value.status == 413


def test_upload_failure_tombstones_and_retains_retryable_cleanup_job(services):
    caller = _caller(services)
    intent = _intent(services, caller, "upload-fails", "Failure", "synthetic payload")

    class BrokenStore:
        def put(self, key, data):
            raise OSError("raw provider detail must not escape")

        def delete(self, key):
            raise OSError("cleanup is retryable")

    services.objects = BrokenStore()
    with pytest.raises(DomainError) as failure:
        upload_document(
            services,
            caller,
            "Failure",
            "synthetic payload",
            True,
            intent,
            request_id="req-failure",
        )
    assert failure.value.status == 503
    conn = services.connect()
    try:
        row = conn.execute(
            "SELECT status FROM documents WHERE owner_user_id=?", (caller.user_id,)
        ).fetchone()
        job = conn.execute("SELECT state,last_error_code FROM document_jobs").fetchone()
    finally:
        conn.close()
    assert row["status"] == "deleted"
    assert job["state"] == "cleanup"
    assert job["last_error_code"] == "upload_failed"

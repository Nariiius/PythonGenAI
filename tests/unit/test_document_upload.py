from app.domain.idempotency import build_intent
from app.domain.types import Caller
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

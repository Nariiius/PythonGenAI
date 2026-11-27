def test_upload_endpoint_is_authenticated_synthetic_and_idempotent(client, buyer_a):
    body = {
        "title": "Synthetic notes",
        "text": "A short synthetic note about gold costs.",
        "synthetic": True,
    }
    headers = {**buyer_a, "Idempotency-Key": "document-upload-1"}
    created = client.post("/documents", headers=headers, json=body)
    assert created.status_code == 201
    assert created.json()["status"] == "active"

    replay = client.post("/documents", headers=headers, json=body)
    assert replay.status_code == 200
    assert replay.json()["document_id"] == created.json()["document_id"]
    assert replay.json()["idempotent_replay"] is True

    changed = client.post("/documents", headers=headers, json={**body, "text": "Changed note"})
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "idempotency_mismatch"


def test_upload_endpoint_rejects_missing_auth_and_non_synthetic(client, buyer_a):
    body = {"title": "Notes", "text": "Synthetic text", "synthetic": True}
    assert client.post("/documents", json=body).status_code == 401
    rejected = client.post("/documents", headers=buyer_a, json={**body, "synthetic": False})
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "synthetic_document_required"


def test_document_list_and_download_are_owner_scoped(client, buyer_a, buyer_b):
    created = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Private", "text": "Only buyer A may read this.", "synthetic": True},
    )
    document_id = created.json()["document_id"]

    listing = client.get("/documents", headers=buyer_a)
    assert [item["document_id"] for item in listing.json()["items"]] == [document_id]
    assert client.get("/documents", headers=buyer_b).json()["items"] == []

    downloaded = client.get(f"/documents/{document_id}", headers=buyer_a)
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"].startswith("text/plain")
    assert downloaded.text == "Only buyer A may read this."
    foreign = client.get(f"/documents/{document_id}", headers=buyer_b)
    assert foreign.status_code == 404
    assert foreign.json()["error"]["code"] == "not_found"


def test_delete_removes_search_visibility_before_object_cleanup(client, buyer_a, services):
    created = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Delete me", "text": "Distinctive searchable phrase.", "synthetic": True},
    )
    document_id = created.json()["document_id"]
    deleted = client.delete(
        f"/documents/{document_id}", headers={**buyer_a, "Idempotency-Key": "delete-doc-1"}
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted.json()["cleanup_pending"] is False

    replay = client.delete(
        f"/documents/{document_id}", headers={**buyer_a, "Idempotency-Key": "delete-doc-1"}
    )
    assert replay.json()["idempotent_replay"] is True
    assert client.get("/documents", headers=buyer_a).json()["items"] == []
    assert client.get(f"/documents/{document_id}", headers=buyer_a).status_code == 404

    conn = services.connect()
    try:
        status = conn.execute(
            "SELECT status FROM documents WHERE document_id=?", (document_id,)
        ).fetchone()["status"]
        chunks = conn.execute(
            "SELECT COUNT(*) FROM chunks WHERE document_id=?", (document_id,)
        ).fetchone()[0]
        matches = conn.execute(
            "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH 'Distinctive'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert status == "deleted"
    assert chunks == 0 and matches == 0


def test_upload_indexes_the_last_accepted_passage_and_rejects_truncation(client, buyer_a, services):
    from app.agent.retrieval import retrieve
    from app.domain.types import Caller

    max_words = 96 + 95 * 80
    final_phrase = "opalwatermark"
    accepted_text = "a " * (max_words - 1) + final_phrase
    body = {"title": "Search boundary", "text": accepted_text, "synthetic": True}
    created = client.post("/documents", headers=buyer_a, json=body)
    assert created.status_code == 201
    identity = client.get("/me", headers=buyer_a).json()
    owner = Caller(identity["user_id"], "demo", "buyer")
    search = retrieve(services, owner, final_phrase, private_only=True)
    assert search[0].document_id == created.json()["document_id"]
    assert final_phrase in search[0].body
    oversized = client.post(
        "/documents", headers=buyer_a, json={**body, "text": accepted_text + " z"}
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "document_index_too_large"
    assert len(client.get("/documents", headers=buyer_a).json()["items"]) == 1


def test_upload_replay_avoids_embedder_and_respects_erasure(client, buyer_a, services, monkeypatch):
    body = {"title": "Indexed", "text": "This document is already searchable.", "synthetic": True}
    headers = {**buyer_a, "Idempotency-Key": "document-encoder-replay"}
    original = client.post("/documents", headers=headers, json=body)
    assert original.status_code == 201
    calls = []

    def broken_encode(chunks):
        calls.append(len(chunks))
        raise RuntimeError("adapter error")

    monkeypatch.setattr(services.embedder, "encode", broken_encode)
    replay = client.post("/documents", headers=headers, json=body)
    assert replay.status_code == 200
    assert replay.json() == {**original.json(), "idempotent_replay": True}
    assert calls == []
    fresh = client.post("/documents", headers=buyer_a, json={**body, "title": "New upload"})
    assert fresh.status_code == 503 and fresh.json()["error"]["code"] == "embedding_failed"
    assert calls == [1]
    doc_id = original.json()["document_id"]
    assert client.delete(f"/documents/{doc_id}", headers=buyer_a).status_code == 200
    assert client.post("/documents", headers=headers, json=body).status_code == 410
    assert calls == [1]

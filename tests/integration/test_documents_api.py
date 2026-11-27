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

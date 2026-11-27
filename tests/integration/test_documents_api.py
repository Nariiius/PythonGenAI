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

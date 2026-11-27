def test_memory_api_requires_consent_and_is_owned(client, buyer_a, buyer_b):
    refused = client.post(
        "/memory",
        headers=buyer_a,
        json={"key": "reply_language", "value": "hinglish", "consent": False},
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "consent_required"

    saved = client.post(
        "/memory",
        headers={**buyer_a, "Idempotency-Key": "memory-hinglish"},
        json={"key": "reply_language", "value": "hinglish", "consent": True},
    )
    assert saved.status_code == 200
    assert saved.json()["idempotent_replay"] is False
    assert client.get("/memory", headers=buyer_a).json()["items"][0]["value"] == "hinglish"
    assert client.get("/memory", headers=buyer_b).json()["items"] == []

    deleted = client.delete(
        "/memory/reply_language",
        headers={**buyer_a, "Idempotency-Key": "delete-hinglish"},
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get("/memory", headers=buyer_a).json()["items"] == []

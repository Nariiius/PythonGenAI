def test_conversation_create_replay_and_owner_scope(client, buyer_a, buyer_b):
    headers = {**buyer_a, "Idempotency-Key": "new-conversation-1"}
    first = client.post("/conversations", headers=headers, json={})
    replay = client.post("/conversations", headers=headers, json={})

    assert first.status_code == 201
    assert first.json()["idempotent_replay"] is False
    assert replay.json()["conversation_id"] == first.json()["conversation_id"]
    assert replay.json()["idempotent_replay"] is True
    conversation_id = first.json()["conversation_id"]

    listed = client.get("/conversations", headers=buyer_a)
    assert [row["conversation_id"] for row in listed.json()["items"]] == [conversation_id]
    assert client.get("/conversations", headers=buyer_b).json()["items"] == []
    foreign = client.get(f"/conversations/{conversation_id}/turns", headers=buyer_b)
    assert foreign.status_code == 404


def test_conversation_turns_are_paginated_and_sanitized(client, buyer_a):
    created = client.post("/conversations", headers=buyer_a, json={}).json()
    conversation_id = created["conversation_id"]
    sent = client.post(
        "/chat",
        headers={**buyer_a, "Idempotency-Key": "history-chat-1"},
        json={"message": "gold", "conversation_id": conversation_id},
    )
    assert sent.status_code == 200

    page = client.get(f"/conversations/{conversation_id}/turns?limit=1&offset=0", headers=buyer_a)
    assert page.status_code == 200
    assert page.json()["has_more"] is False
    assert len(page.json()["items"]) == 1
    assert page.json()["items"][0]["message"] == "clarify chars=4"


def test_conversation_turn_page_rejects_invalid_limit(client, buyer_a):
    created = client.post("/conversations", headers=buyer_a, json={}).json()
    response = client.get(
        f"/conversations/{created['conversation_id']}/turns?limit=101", headers=buyer_a
    )
    assert response.status_code == 422


def test_deleting_conversation_erases_turns_and_chat_replay(client, buyer_a):
    sent = client.post(
        "/chat",
        headers={**buyer_a, "Idempotency-Key": "default-chat-before-delete"},
        json={"message": "gold"},
    )
    conversation_id = sent.json()["conversation_id"]
    delete_headers = {**buyer_a, "Idempotency-Key": "delete-default-chat"}
    deleted = client.delete(f"/conversations/{conversation_id}", headers=delete_headers)
    replay = client.delete(f"/conversations/{conversation_id}", headers=delete_headers)

    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert deleted.json()["idempotent_replay"] is False
    assert replay.json()["idempotent_replay"] is True
    assert client.get("/conversations", headers=buyer_a).json()["items"] == []
    assert client.get(f"/conversations/{conversation_id}/turns", headers=buyer_a).status_code == 404
    original_replay = client.post(
        "/chat",
        headers={**buyer_a, "Idempotency-Key": "default-chat-before-delete"},
        json={"message": "gold"},
    )
    assert original_replay.status_code == 410


def test_deleted_conversation_cannot_be_reused_for_chat(client, buyer_a):
    created = client.post("/conversations", headers=buyer_a, json={}).json()
    conversation_id = created["conversation_id"]
    assert client.delete(f"/conversations/{conversation_id}", headers=buyer_a).status_code == 200

    response = client.post(
        "/chat", headers=buyer_a, json={"message": "gold", "conversation_id": conversation_id}
    )
    assert response.status_code == 404

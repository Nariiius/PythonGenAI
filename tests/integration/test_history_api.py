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

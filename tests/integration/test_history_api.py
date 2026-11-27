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


def test_export_and_delete_all_chat_memory_preserves_other_user(client, buyer_a, buyer_b):
    first_chat = client.post(
        "/chat",
        headers={**buyer_a, "Idempotency-Key": "privacy-chat-a"},
        json={"message": "gold"},
    )
    client.post(
        "/memory",
        headers={**buyer_a, "Idempotency-Key": "privacy-memory-a"},
        json={"key": "reply_language", "value": "hinglish", "consent": True},
    )
    preview = client.post(
        "/purchases/preview",
        headers={**buyer_a, "Idempotency-Key": "privacy-ledger-preview"},
        json={"total_inr": "10.00"},
    ).json()
    client.post(
        "/purchases",
        headers={**buyer_a, "Idempotency-Key": "privacy-ledger-confirm"},
        json={"proposal_id": preview["proposal_id"]},
    )
    client.post(
        "/chat",
        headers={**buyer_b, "Idempotency-Key": "privacy-chat-b"},
        json={"message": "gold"},
    )
    client.post(
        "/memory",
        headers={**buyer_b, "Idempotency-Key": "privacy-memory-b"},
        json={"key": "reply_language", "value": "en", "consent": True},
    )

    exported = client.get("/privacy/export", headers=buyer_a)
    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    data = exported.json()
    assert len(data["conversations"]) == 1
    assert data["conversations"][0]["turns"][0]["message"] == "clarify chars=4"
    assert data["preferences"][0]["value"] == "hinglish"

    delete_headers = {**buyer_a, "Idempotency-Key": "privacy-delete-all-a"}
    deleted = client.delete("/privacy/chat-and-memory", headers=delete_headers)
    replay = client.delete("/privacy/chat-and-memory", headers=delete_headers)
    assert deleted.json()["deleted"] is True
    assert deleted.json()["idempotent_replay"] is False
    assert replay.json()["idempotent_replay"] is True
    assert client.get("/conversations", headers=buyer_a).json()["items"] == []
    assert client.get("/memory", headers=buyer_a).json()["items"] == []
    assert (
        len(
            client.get(
                "/users/11111111-1111-4111-8111-111111111111/ledger", headers=buyer_a
            ).json()["items"]
        )
        == 1
    )
    erased_replay = client.post(
        "/chat",
        headers={**buyer_a, "Idempotency-Key": "privacy-chat-a"},
        json={"message": "gold"},
    )
    assert erased_replay.status_code == 410
    assert client.get("/conversations", headers=buyer_b).json()["items"]
    assert client.get("/memory", headers=buyer_b).json()["items"][0]["value"] == "en"

    assert first_chat.status_code == 200


def test_deletion_wins_against_chat_that_has_prepared_a_purchase(client, buyer_a, db, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.agent import service

    started = Event()
    resume = Event()
    prepare = service.prepare_purchase

    def delayed_prepare(*args, **kwargs):
        terms = prepare(*args, **kwargs)
        started.set()
        assert resume.wait(timeout=5)
        return terms

    monkeypatch.setattr(service, "prepare_purchase", delayed_prepare)
    conversation = client.post("/conversations", headers=buyer_a).json()["conversation_id"]
    path = f"/conversations/{conversation}"
    with ThreadPoolExecutor() as executor:
        pending = executor.submit(
            client.post,
            "/chat",
            headers={**buyer_a, "Idempotency-Key": "concurrent-delete"},
            json={"conversation_id": conversation, "message": "Buy ₹500 of gold"},
        )
        try:
            assert started.wait(timeout=5)
            assert client.delete(path, headers=buyer_a).status_code == 200
        finally:
            resume.set()
        assert pending.result(timeout=5).status_code == 410
    assert client.get(path + "/turns", headers=buyer_a).status_code == 404
    assert client.get("/privacy/export", headers=buyer_a).json()["conversations"] == []
    assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM turns").fetchone()[0] == 0
    assert (
        db.execute(
            "SELECT COUNT(*) FROM idempotency_records WHERE operation='chat.turn'"
        ).fetchone()[0]
        == 0
    )


def test_conversation_create_replay_status_and_erasure(client, buyer_a, services):
    from datetime import UTC, datetime

    from app.domain.clock import FixedClock

    services.clock = FixedClock(datetime(2027, 1, 1, tzinfo=UTC))
    keyless = client.post("/conversations", headers=buyer_a)
    retry = client.post("/conversations", headers=buyer_a)
    assert keyless.status_code == 201
    assert retry.status_code == 200
    assert retry.json() == {**keyless.json(), "idempotent_replay": True}

    headers = {**buyer_a, "Idempotency-Key": "erased-conversation-creation"}
    created = client.post("/conversations", headers=headers)
    assert created.status_code == 201
    identifier = created.json()["conversation_id"]
    assert identifier != keyless.json()["conversation_id"]
    replay = client.post("/conversations", headers=headers)
    assert replay.status_code == 200 and replay.json()["conversation_id"] == identifier
    assert client.delete(f"/conversations/{identifier}", headers=buyer_a).status_code == 200
    erased = client.post("/conversations", headers=headers)
    assert erased.status_code == 410 and erased.json()["error"]["code"] == "replay_erased"
    services.clock.advance(seconds=61)
    assert client.post("/conversations", headers=buyer_a).status_code == 201

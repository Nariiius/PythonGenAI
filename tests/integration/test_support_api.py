def test_support_ticket_handoff_enforces_roles_ownership_and_replay(
    client, buyer_a, buyer_b, operator, credentials
):
    turn = client.post(
        "/chat", headers=buyer_a, json={"message": "Is gold a good investment?"}
    ).json()
    body = {"category": "question", "turn_id": turn["turn_id"]}
    headers = {**buyer_a, "Idempotency-Key": "support-open-1"}
    created = client.post("/support/tickets", headers=headers, json=body)
    assert created.status_code == 201
    ticket = created.json()
    assert ticket["status"] == "pending"
    assert ticket["summary_code"] == "question_gold_qa_answered"
    assert "Is gold a good investment?" not in ticket["summary_code"]

    replay = client.post("/support/tickets", headers=headers, json=body)
    assert replay.status_code == 200
    assert replay.json()["ticket_id"] == ticket["ticket_id"]
    assert replay.json()["idempotent_replay"] is True

    assert (
        client.get("/support/tickets", headers=buyer_a).json()["items"][0]["ticket_id"]
        == ticket["ticket_id"]
    )
    assert client.get("/support/tickets", headers=buyer_b).json()["items"] == []
    assert client.get(f"/support/tickets/{ticket['ticket_id']}", headers=buyer_b).status_code == 404
    assert client.get("/operator/tickets", headers=buyer_a).status_code == 403

    operator_list = client.get("/operator/tickets?status=pending", headers=operator)
    assert operator_list.status_code == 200
    assert operator_list.json()["items"][0]["owner_user_id"] == credentials["buyer_a"]["user_id"]
    resolve_headers = {**operator, "Idempotency-Key": "support-resolve-1"}
    resolved = client.post(
        f"/operator/tickets/{ticket['ticket_id']}/resolve",
        headers=resolve_headers,
        json={"resolution": "answered"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolution"] == "answered"

    replayed_resolution = client.post(
        f"/operator/tickets/{ticket['ticket_id']}/resolve",
        headers=resolve_headers,
        json={"resolution": "answered"},
    )
    assert replayed_resolution.json()["idempotent_replay"] is True
    changed = client.post(
        f"/operator/tickets/{ticket['ticket_id']}/resolve",
        headers={**operator, "Idempotency-Key": "support-resolve-2"},
        json={"resolution": "closed"},
    )
    assert changed.status_code == 409
    assert changed.json()["error"]["code"] == "ticket_resolved"


def test_support_ticket_rejects_foreign_turn_and_unknown_category(client, buyer_a, buyer_b):
    turn = client.post(
        "/chat", headers=buyer_a, json={"message": "Is gold a good investment?"}
    ).json()
    foreign_turn = client.post(
        "/support/tickets",
        headers=buyer_b,
        json={"category": "question", "turn_id": turn["turn_id"]},
    )
    assert foreign_turn.status_code == 404
    invalid = client.post(
        "/support/tickets", headers=buyer_a, json={"category": "other", "turn_id": None}
    )
    assert invalid.status_code == 422

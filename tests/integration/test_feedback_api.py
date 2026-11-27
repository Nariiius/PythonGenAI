def test_feedback_is_owned_replaceable_idempotent_and_safe_for_operator_review(
    client, buyer_a, buyer_b, operator, services
):
    message = "My gold note has private wording that must not leave the turn."
    turn = client.post("/chat", headers=buyer_a, json={"message": message}).json()
    body = {"turn_id": turn["turn_id"], "rating": "helpful"}
    headers = {**buyer_a, "Idempotency-Key": "feedback-helpful-1"}
    created = client.post("/feedback", headers=headers, json=body)
    assert created.status_code == 200
    assert created.json()["rating"] == "helpful"
    assert created.json()["idempotent_replay"] is False

    replay = client.post("/feedback", headers=headers, json=body)
    assert replay.json()["idempotent_replay"] is True
    foreign = client.post(
        "/feedback",
        headers=buyer_b,
        json={"turn_id": turn["turn_id"], "rating": "unhelpful"},
    )
    assert foreign.status_code == 404

    updated = client.post(
        "/feedback",
        headers={**buyer_a, "Idempotency-Key": "feedback-unhelpful-1"},
        json={"turn_id": turn["turn_id"], "rating": "unhelpful"},
    )
    assert updated.json()["rating"] == "unhelpful"

    reviewed = client.get("/operator/feedback", headers=operator)
    assert reviewed.status_code == 200
    item = reviewed.json()["items"][0]
    assert item["turn_id"] == turn["turn_id"]
    assert item["rating"] == "unhelpful"
    assert "message" not in item and message not in str(reviewed.json())
    assert client.get("/operator/feedback", headers=buyer_a).status_code == 403

    conn = services.connect()
    try:
        rows = conn.execute(
            "SELECT rating FROM feedback WHERE turn_id=?", (turn["turn_id"],)
        ).fetchall()
    finally:
        conn.close()
    assert [row["rating"] for row in rows] == ["unhelpful"]

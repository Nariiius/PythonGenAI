def test_operator_write_pause_blocks_new_confirmation_but_preserves_replays(
    client, buyer_a, operator, services
):
    preview = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": "100.00"})
    proposal_id = preview.json()["proposal_id"]
    confirmation = {"proposal_id": proposal_id}
    confirm_headers = {**buyer_a, "Idempotency-Key": "confirm-before-pause"}
    committed = client.post("/purchases", headers=confirm_headers, json=confirmation)
    assert committed.status_code == 201

    paused_headers = {**operator, "Idempotency-Key": "write-pause-on"}
    paused = client.post("/operator/write-pause", headers=paused_headers, json={"paused": True})
    assert paused.status_code == 200
    assert paused.json()["paused"] is True
    assert paused.json()["version"] == 2
    replayed_pause = client.post(
        "/operator/write-pause", headers=paused_headers, json={"paused": True}
    )
    assert replayed_pause.json()["idempotent_replay"] is True
    assert (
        client.post("/operator/write-pause", headers=buyer_a, json={"paused": False}).status_code
        == 403
    )

    receipt_replay = client.post("/purchases", headers=confirm_headers, json=confirmation)
    assert receipt_replay.status_code == 200
    assert receipt_replay.json()["ledger_tx_id"] == committed.json()["ledger_tx_id"]
    assert receipt_replay.json()["idempotent_replay"] is True

    second_preview = client.post(
        "/purchases/preview", headers=buyer_a, json={"total_inr": "200.00"}
    )
    blocked = client.post(
        "/purchases",
        headers={**buyer_a, "Idempotency-Key": "confirm-during-pause"},
        json={"proposal_id": second_preview.json()["proposal_id"]},
    )
    assert blocked.status_code == 503
    assert blocked.json()["error"]["code"] == "financial_write_paused"

    conn = services.connect()
    try:
        count = conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
    finally:
        conn.close()
    assert count == 1

    resumed = client.post(
        "/operator/write-pause",
        headers={**operator, "Idempotency-Key": "write-pause-off"},
        json={"paused": False},
    )
    assert resumed.status_code == 200
    assert resumed.json()["version"] == 3


def test_headerless_pause_uses_current_state(client, buyer_a, operator):
    for version, paused in enumerate((True, False, True), start=2):
        response = client.post("/operator/write-pause", headers=operator, json={"paused": paused})
        assert response.json() == {
            "paused": paused, "version": version, "idempotent_replay": False
        }
    repeated = client.post("/operator/write-pause", headers=operator, json={"paused": True})
    assert repeated.json() == {"paused": True, "version": 4, "idempotent_replay": True}
    preview = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": "100"})
    blocked = client.post(
        "/purchases", headers=buyer_a, json={"proposal_id": preview.json()["proposal_id"]}
    )
    assert blocked.status_code == 503
    assert blocked.json()["error"]["code"] == "financial_write_paused"

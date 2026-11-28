from __future__ import annotations

import pytest


def test_purchase_preview_confirm_and_replay(client, buyer_a):
    preview = client.post(
        "/purchases/preview",
        headers={**buyer_a, "Idempotency-Key": "preview-333"},
        json={"total_inr": "333.33"},
    )
    assert preview.status_code == 201
    proposal = preview.json()
    assert proposal["breakdown"] == {
        "total_inr": "333.33",
        "gold_value_inr": "323.62",
        "gst_inr": "9.71",
        "buy_price_per_gram": "7768.00",
        "grams": "0.0417",
    }
    assert proposal["idempotent_replay"] is False

    same_preview = client.post(
        "/purchases/preview",
        headers={**buyer_a, "Idempotency-Key": "preview-333"},
        json={"total_inr": "333.33"},
    )
    assert same_preview.status_code == 200
    assert same_preview.json()["proposal_id"] == proposal["proposal_id"]
    assert same_preview.json()["idempotent_replay"] is True

    confirmation = client.post(
        "/purchases",
        headers={**buyer_a, "Idempotency-Key": "confirm-333"},
        json={"proposal_id": proposal["proposal_id"]},
    )
    assert confirmation.status_code == 201
    receipt = confirmation.json()
    assert receipt["breakdown"] == proposal["breakdown"]
    assert receipt["idempotent_replay"] is False

    replay = client.post(
        "/purchases",
        headers={**buyer_a, "Idempotency-Key": "confirm-333"},
        json={"proposal_id": proposal["proposal_id"]},
    )
    assert replay.status_code == 200
    assert replay.json()["ledger_tx_id"] == receipt["ledger_tx_id"]
    assert replay.json()["idempotent_replay"] is True

    ledger = client.get(
        f"/users/{client.get('/me', headers=buyer_a).json()['user_id']}/ledger", headers=buyer_a
    )
    assert ledger.status_code == 200
    assert len(ledger.json()["items"]) == 1
    assert ledger.json()["items"][0]["ledger_tx_id"] == receipt["ledger_tx_id"]


def test_purchase_proposal_is_not_visible_to_another_buyer(client, buyer_a, buyer_b):
    preview = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": "10.00"})
    proposal_id = preview.json()["proposal_id"]
    response = client.post("/purchases", headers=buyer_b, json={"proposal_id": proposal_id})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_purchase_rejects_numeric_json_amount(client, buyer_a):
    response = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": 10})
    assert response.status_code == 422


@pytest.mark.parametrize(
    ("endpoint", "details"),
    [
        ("/purchases", {"total_inr": "500"}),
        ("/sips", {"total_inr": "500", "frequency": "monthly"}),
    ],
)
def test_revoked_proposal_cannot_be_confirmed(client, buyer_a, db, endpoint, details):
    preview = client.post(f"{endpoint}/preview", headers=buyer_a, json=details)
    body = {"proposal_id": preview.json()["proposal_id"]}
    db.execute("UPDATE proposals SET revoked_at=created_at WHERE proposal_id=?", (body["proposal_id"],))
    db.commit()

    response = client.post(endpoint, headers=buyer_a, json=body)
    assert (response.status_code, response.json()["error"]["code"]) == (409, "proposal_revoked")
    assert db.execute("SELECT COUNT(*) FROM sips").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0


def test_confirmation_checks_against_the_breakdown_shown_to_buyer(client, buyer_a, services):
    import json

    from app.infra.db import write_tx

    preview = client.post("/purchases/preview", headers=buyer_a, json={"total_inr": "500"})
    proposal_id = preview.json()["proposal_id"]
    with write_tx(services.connect) as conn:
        raw = conn.execute("SELECT terms_json FROM proposals WHERE proposal_id=?", (proposal_id,))
        terms = json.loads(raw.fetchone()["terms_json"])
        terms["breakdown"]["grams"] = "0.9000"
        conn.execute(
            "UPDATE proposals SET terms_json=? WHERE proposal_id=?", (json.dumps(terms), proposal_id)
        )
    response = client.post("/purchases", headers=buyer_a, json={"proposal_id": proposal_id})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_terms_mismatch"
    with services.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0

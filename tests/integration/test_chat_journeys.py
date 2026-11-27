"""Conversations where a buyer supplies details or changes direction across turns."""

import uuid


def chat(client, buyer, message):
    response = client.post(
        "/chat", headers={**buyer, "Idempotency-Key": uuid.uuid4().hex}, json={"message": message}
    )
    assert response.status_code == 200
    return response.json()


def test_changing_the_budget_keeps_the_original_schedule(client, buyer_a):
    first = chat(client, buyer_a, "Start a monthly SIP of 250 from 2030-04-10")["proposal"]
    revised = chat(client, buyer_a, "Actually make it 300")["proposal"]
    assert first["next_dates"] == revised["next_dates"]
    assert revised["total_inr"] == "300.00" and revised["frequency"] == "monthly"


def test_repricing_after_a_purchase_question_stays_informational(client, buyer_a, db):
    chat(client, buyer_a, "Buy gold worth 200")
    tax = chat(client, buyer_a, "What about 3% GST?")
    assert tax["intent"] == "gold_qa" and tax["actions"] == []
    chat(client, buyer_a, "How much gold for 500 rupees?")
    revised = chat(client, buyer_a, "What about 700 instead?")
    assert revised["quote"]["total_inr"] == "700.00" and revised["actions"] == []
    assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1

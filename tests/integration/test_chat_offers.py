"""Follow the offers through the same chat endpoint as the dashboard."""

import uuid

import pytest


def say(client, buyer, message, *, key=None):
    headers = {**buyer, "Idempotency-Key": key or uuid.uuid4().hex}
    response = client.post("/chat", headers=headers, json={"message": message})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(
    ("question", "accept", "invitation"),
    [
        ("How much gold can I buy for 333.33 rupees?", "Yeah, show me!", "Want to see"),
        ("333.33 ka gold kitna milega?", "Haan, dikha do", "schedule dikhaun"),
    ],
)
def test_quote_offers_the_same_budget_as_an_optional_monthly_preview(
    client, buyer_a, buyer_b, db, question, accept, invitation
):
    quote = say(client, buyer_a, question)
    assert invitation in quote["reply"] and quote["actions"] == []
    assert say(client, buyer_b, accept)["actions"] == []
    preview = say(client, buyer_a, accept, key="see-the-plan")
    proposal = preview["proposal"]
    assert proposal["total_inr"] == "333.33" and proposal["frequency"] == "monthly"
    assert proposal["next_dates"][0] in preview["reply"]
    assert [a["kind"] for a in preview["actions"]] == ["confirm_sip"]
    assert say(client, buyer_a, accept, key="see-the-plan")["turn_id"] == preview["turn_id"]
    assert db.execute("SELECT COUNT(*) FROM sips").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0


def test_passing_on_preview_ends_offer_and_next_quote_stays_a_quote(client, buyer_a, db):
    say(client, buyer_a, "How much gold for 500 rupees?")
    decline = say(client, buyer_a, "No thanks")
    assert decline["actions"] == [] and "sip" not in decline["reply"].lower()
    assert say(client, buyer_a, "yes please")["actions"] == []
    next_quote = say(client, buyer_a, "How much gold for 200 rupees?")
    assert next_quote["quote"]["total_inr"] == "200.00" and "follow_up" not in next_quote
    assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 0


def test_browsing_and_outage_do_not_trigger_an_offer(client, buyer_a, services):
    quote = say(client, buyer_a, "How much gold for 100 rupees? Just browsing.")
    assert quote["quote"]["total_inr"] == "100.00" and "follow_up" not in quote
    services.settings.simulate_price_outage = True
    cached = say(client, buyer_a, "How much gold for 120 rupees?")
    assert "cached" in cached["reply"] and "follow_up" not in cached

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


def test_answers_to_missing_details_are_scoped_to_the_question(client, buyer_a, buyer_b, db):
    chat(client, buyer_a, "I'd like to buy some gold")
    assert chat(client, buyer_b, "₹650 please")["actions"] == []
    result = chat(client, buyer_a, "₹650 please")
    assert result["proposal"]["breakdown"]["total_inr"] == "650.00"
    chat(client, buyer_a, "mujhe gold kharidna hai")
    assert chat(client, buyer_a, "500 rupaye")["language"] == "hinglish"
    chat(client, buyer_a, "I'd like a weekly SIP")
    sip = chat(client, buyer_a, "350 rupees")["proposal"]
    assert (sip["total_inr"], sip["frequency"]) == ("350.00", "weekly")
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 0


def test_sip_slots_survive_three_turns_and_keyless_replays(client, buyer_a, db):
    def say(message):
        return client.post("/chat", headers=buyer_a, json={"message": message}).json()

    say("Start a SIP from 2030-04-10")
    assert say("750")["outcome"] == "clarification"
    final = say("monthly")
    assert final["proposal"]["start_date"] == "2030-04-10"
    assert final["proposal"]["total_inr"] == "750.00"
    assert say("monthly") == {**final, "idempotent_replay": True}
    assert db.execute("SELECT COUNT(*) FROM sips").fetchone()[0] == 0


def test_tax_followups_use_the_current_quote_even_without_keys(client, buyer_a):
    def say(message):
        return client.post("/chat", headers=buyer_a, json={"message": message}).json()

    for amount, tax in [("500", "14.56"), ("700", "20.39")]:
        say(f"How much gold for {amount} rupees?")
        answer = say("And how much is the tax on that?")
        assert f"₹{tax} GST" in answer["reply"]
        assert answer["actions"] == [] and answer["model_mode"] == "offline"
        assert say("And how much is the tax on that?")["idempotent_replay"]
    say("How much gold for 2500 rupees?")
    assert "₹72.82 GST" in say("and how much GST is in that?")["reply"]
    assert "₹72.82 GST" in say("aur isme gst kitna hai?")["reply"]


def test_after_a_purchase_the_assistant_points_to_the_actual_ledger(client, buyer_a, db):
    proposal = chat(client, buyer_a, "Buy gold worth 200")["proposal"]
    receipt = client.post(
        "/purchases", headers=buyer_a, json={"proposal_id": proposal["proposal_id"]}
    )
    assert receipt.status_code == 201
    answer = chat(client, buyer_a, "Where can I see my purchases?")
    assert "Ledger" in answer["reply"] and "Refresh" in answer["reply"]
    assert answer["model_mode"] == "offline" and answer["actions"] == []
    decline = chat(client, buyer_a, "don't buy anything")
    assert decline["outcome"] == "clarification" and decline["actions"] == []
    assert db.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 1


def test_a_language_switch_lasts_for_this_conversation_only(client, buyer_a):
    def ask(message, conversation=None):
        return client.post(
            "/chat", headers=buyer_a, json={"message": message, "conversation_id": conversation}
        ).json()

    question = "Are returns guaranteed?"
    assert ask(question)["language"] == "en"
    ask("in Hinglish please")
    switched = ask(question)
    assert switched["language"] == "hinglish" and "nahi" in switched["reply"]
    fresh = client.post("/conversations", headers=buyer_a).json()["conversation_id"]
    assert ask(question, fresh)["language"] == "en"
    ask("switch to English")
    assert ask(question)["language"] == "en"
    ask("actually in hinglish please")
    assert ask(question)["language"] == "hinglish"
    assert ask("can you explain that more simply?")["intent"] == "gold_qa"


def test_restate_a_comparison_in_hinglish_without_a_model(client, buyer_a):
    chat(client, buyer_a, "Gold or an FD for a year?")
    translated = chat(client, buyer_a, "in Hinglish please")
    assert "FD ka interest" in translated["reply"] and "Gold" in translated["reply"]
    assert translated["actions"] == []


def test_choosing_between_budgets_leads_to_a_quote(client, buyer_a, db):
    chat(client, buyer_a, "Buy gold worth 200")
    choose = chat(client, buyer_a, "Would you use 200 or 300?")
    assert choose["outcome"] == "clarification" and choose["actions"] == []
    chosen = chat(client, buyer_a, "300 please")
    assert chosen["quote"]["total_inr"] == "300.00" and chosen["actions"] == []
    assert db.execute("SELECT COUNT(*) FROM proposals").fetchone()[0] == 1


def test_thanks_closes_the_conversation_without_another_offer(client, buyer_a):
    quote = chat(client, buyer_a, "How much gold for 500 rupees?")
    assert quote["follow_up"]["kind"] == "monthly_preview"
    closing = chat(client, buyer_a, "Thanks, that's all for now.")
    assert closing["reply"] == "You're welcome!"
    assert closing["actions"] == [] and "follow_up" not in closing


def test_sip_explanation_keeps_the_topic_for_pause_and_resume(client, buyer_a):
    intro = chat(client, buyer_a, "What's a gold SIP?")
    pause = chat(client, buyer_a, "What if I need to take a break?")
    resume = chat(client, buyer_a, "What happens after I resume?")
    assert len({turn["reply"] for turn in (intro, pause, resume)}) == 3
    assert "while it’s paused" in pause["reply"]
    assert "next scheduled date" in resume["reply"]
    assert pause["model_mode"] == resume["model_mode"] == "offline"
    assert all(turn["actions"] == [] for turn in (intro, pause, resume))


def test_new_buyer_gets_distinct_answers_about_risk_and_cost(client, buyer_a):
    chat(client, buyer_a, "What is digital gold?")
    risk = chat(client, buyer_a, "Could I lose money on it?")
    cost = chat(client, buyer_a, "What costs am I paying then?")
    assert "fall below what you paid" in risk["reply"]
    assert "3% GST" in cost["reply"]
    assert risk["actions"] == cost["actions"] == []


def test_fd_follow_up_and_simplification_stay_on_topic(client, buyer_a):
    chat(client, buyer_a, "Does gold pay me anything every month?")
    compare = chat(client, buyer_a, "Would an FD be different?")
    simpler = chat(client, buyer_a, "Can you explain the difference in simple terms?")
    assert "An FD's interest" in compare["reply"]
    assert simpler["reply"].startswith("An FD pays an agreed rate of interest.")
    assert len(simpler["reply"]) < len(compare["reply"])


def test_income_and_gain_questions_explain_different_things(client, buyer_a):
    income = chat(client, buyer_a, "Does gold pay me anything every month?")
    gain = chat(client, buyer_a, "So how do I actually make money?")
    assert "monthly payout" in income["reply"]
    assert "selling for more than you paid" in gain["reply"]
    assert income["reply"] != gain["reply"]

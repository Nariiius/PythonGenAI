from decimal import Decimal

from app.agent.facts import FACTS, fact_texts
from app.domain.money import calculate_purchase


def test_gst_example_matches_the_money_code():
    breakdown = calculate_purchase(Decimal("500.00"), Decimal("7768.00"), maximum=Decimal("200000"))
    gst = dict(FACTS)["gst"]
    assert f"{breakdown.gold_value_inr:.2f}" in gst
    assert f"{breakdown.gst_inr:.2f}" in gst
    assert "3% GST" in gst


def test_facts_cover_the_required_topics_and_never_promise_returns():
    keys = {key for key, _ in FACTS}
    assert {"gst", "spread", "regulation", "risk", "fd", "sip", "limits", "scope"} <= keys
    assert "not regulated by SEBI" in dict(FACTS)["regulation"]
    text = " ".join(fact_texts()).lower()
    assert "guaranteed" not in text.replace("never guaranteed", "")
    assert "http" not in text

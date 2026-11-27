from app.agent.replies import draft_reply
from app.agent.router import RouteDecision, route_message
from app.domain.types import Caller, Frequency, Intent, Language, SipRequest


def _caller(services):
    conn = services.connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE role='buyer' LIMIT 1").fetchone()
    finally:
        conn.close()
    return Caller(row["user_id"], row["tenant_id"], row["role"])


def test_gold_advice_is_qualified_and_cited(services):
    draft = draft_reply(
        services,
        _caller(services),
        route_message("Is gold a good investment?"),
        "Is gold a good investment?",
    )
    assert "not SEBI-regulated" in draft.reply
    assert "personalized investment advice" in draft.reply
    assert draft.citations


def test_gold_fd_comparison_uses_rbi_and_sebi_facts(services):
    message = "Should I buy gold or put it in an FD?"
    draft = draft_reply(services, _caller(services), route_message(message), message)
    assert "buy/sell spread" in draft.reply
    assert "early withdrawal" in draft.reply
    assert "not SEBI-regulated" in draft.reply
    assert "personalized investment advice" in draft.reply
    assert {citation.source_id for citation in draft.citations} >= {
        "rbi-term-deposits",
        "sebi-digital-gold",
    }


def test_other_gold_comparisons_stay_deterministic_without_inventing_terms(services):
    message = "Compare gold with mutual funds"
    draft = draft_reply(services, _caller(services), route_message(message), message)
    assert "Without current terms" in draft.reply
    assert "can't compare expected returns" in draft.reply
    assert "rbi-term-deposits" not in {citation.source_id for citation in draft.citations}


def test_outage_quote_does_not_fabricate_price(services):
    from app.infra.db import write_tx

    with write_tx(services.connect) as conn:
        conn.execute("UPDATE settings SET value='true' WHERE name='simulated_price_outage'")
    draft = draft_reply(
        services,
        _caller(services),
        route_message("How much gold for 500 rupees?"),
        "How much gold for 500 rupees?",
    )
    assert draft.outcome == "unavailable"
    assert draft.price.price_inr_per_gram is None
    assert "can’t estimate" in draft.reply


def test_hinglish_response_keeps_hinglish_register(services):
    message = "bhai sona lena chahiye ya nahi abhi?"
    draft = draft_reply(services, _caller(services), route_message(message), message)
    assert "GST" in draft.reply
    assert "SEBI-regulated nahi" in draft.reply


def test_sip_resume_draft_offers_paused_plan_and_handles_none(services):
    from datetime import date
    from decimal import Decimal

    from app.domain.idempotency import build_intent
    from app.domain.sips import confirm_sip, store_sip_proposal, transition_sip
    from app.infra.db import write_tx

    caller = _caller(services)
    decision = RouteDecision(Intent.SIP_RESUME, Language.EN)
    empty = draft_reply(services, caller, decision, "resume my sip")
    assert empty.actions == () and "no paused SIPs" in empty.reply

    now = services.clock.now()
    with write_tx(services.connect) as conn:
        proposal = store_sip_proposal(
            conn,
            services,
            caller,
            SipRequest(Decimal("200"), Frequency.WEEKLY, date(2026, 12, 1), None),
            now=now,
            request_id="req-p",
        )
    sip_intent = build_intent(
        caller,
        "sip.confirm",
        "sip-res-1",
        {"proposal_id": proposal["proposal_id"]},
        "fallback",
        secret=services.secret,
    )
    created, _ = confirm_sip(
        services, caller, proposal["proposal_id"], sip_intent, request_id="req-c"
    )
    pause_intent = build_intent(
        caller,
        "sip.pause",
        "sip-res-2",
        {"sip_id": created["sip_id"], "action": "pause", "expected_version": created["version"]},
        "fallback2",
        secret=services.secret,
    )
    paused, _ = transition_sip(
        services,
        caller,
        created["sip_id"],
        "pause",
        created["version"],
        pause_intent,
        request_id="req-z",
    )
    ready = draft_reply(services, caller, decision, "resume my sip")
    assert [a.kind for a in ready.actions] == ["resume_sip"]
    assert ready.actions[0].expected_version == paused["version"]

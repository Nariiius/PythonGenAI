"""Short offline responses with explicit boundaries and source references."""

from __future__ import annotations

import re
from datetime import date

from ..domain.clock import IST
from ..domain.money import GST_DIVISOR, calculate_purchase, parse_amount
from ..domain.pricing import fetch_price
from ..domain.sips import list_sips
from ..domain.types import (
    Action,
    Caller,
    Citation,
    DomainError,
    DraftTurn,
    Intent,
    Language,
)
from .guardrails import normalize_text
from .router import RouteDecision

SEBI_SOURCE = Citation(
    "sebi-digital-gold",
    "SEBI investor guidance on digital gold",
    "https://www.sebi.gov.in/",
    date(2026, 11, 27),
    "Digital gold products are not regulated by SEBI as securities or commodity derivatives.",
)
INCOME_TAX_SOURCE = Citation(
    "income-tax-portal",
    "Income Tax Department e-Filing portal",
    "https://www.incometax.gov.in/iec/foportal/",
    date(2026, 11, 27),
    "Filing due dates depend on the assessment year and the taxpayer's filing category.",
)
CHECKOUT_SOURCE = Citation(
    "simplify-gold-checkout",
    "Simplify Money gold checkout information",
    "https://www.simplifymoney.in/",
    date(2026, 11, 27),
    "A purchase quote uses the displayed buy rate and includes applicable GST.",
)
RBI_TERM_DEPOSIT_SOURCE = Citation(
    "rbi-term-deposits",
    "RBI FAQ on term deposits",
    "https://rbi.org.in/commonman/English/Scripts/FAQs.aspx?Id=325",
    date(2026, 11, 27),
    "Premature withdrawal is subject to the deposit contract and may include a penalty.",
)


_GST_PERCENT = f"{(GST_DIVISOR - 1) * 100:.0f}%"
_TOPICS = (
    (
        re.compile(r"\b(?:what is|what's|how does) digital gold\b|digital gold\. what is it\b"),
        "Digital gold lets you buy a rupee amount of gold without taking possession of coins or bars. The value of what you buy moves with the gold price.",
        "Digital gold mein aap rupaye ka amount choose karke gold lete hain. Coins ya bars sambhalne ki zaroorat nahi hoti, aur value gold ke rate ke saath badalti hai.",
    ),
    (
        re.compile(r"\b(?:lose money|losses)\b"),
        "Yes. The gold price can fall below what you paid. GST and the gap between buy and sell rates also affect what you get back.",
        "Haan, gold ka daam gir sakta hai. GST aur buy-sell rate ka farq bhi aapko wapas milne wali rakam par asar dalta hai.",
    ),
    (
        re.compile(r"\bpay me\b"),
        "Gold pays no interest or regular income. Holding it won’t give you a monthly payout.",
        "Gold par interest ya regular income nahi milti. Sirf hold karne se har mahine payout nahi aata.",
    ),
    (
        re.compile(r"\bmake money\b"),
        "A gain depends on selling for more than you paid, including GST. The gap between the buy and sell rates affects how much the price has to rise.",
        "Fayda tab hota hai jab bechne par GST mila kar di gayi rakam se zyada mile. Buy aur sell rates ke farq ka bhi asar padta hai.",
    ),
    (
        re.compile(r"\bneed this money\b"),
        "For money you might need soon, timing matters. Gold prices can fall before you need to sell, and this demo has no withdrawal flow.",
        "Agar paise jaldi chahiye, timing important hai. Bechne ke waqt gold ka rate neeche ho sakta hai, aur demo mein withdrawal nahi hai.",
    ),
    (
        re.compile(r"\b(?:sell|selling|withdraw|withdrawal|redeem|cash out|bech\w*)\b"),
        "This demo supports buying gold and SIPs only. There is no sell or withdrawal flow here, so I can’t sell or move gold for you. In general the sell rate is below the buy rate, so the spread matters if you exit early.",
        "Yeh demo sirf gold buy aur SIP support karta hai. Yahan sell ya withdrawal flow nahi hai, isliye main gold sell ya move nahi kar sakta. Aam taur par sell rate buy rate se kam hota hai, isliye jaldi exit karne par spread matter karta hai.",
    ),
    (
        re.compile(r"\b(?:gst|costs?|fees?|charges?|spread|kharcha)\b"),
        f"A purchase carries {_GST_PERCENT} GST, and the buy rate is above the sell rate (the spread). In this demo the amount you enter is the total you pay, with GST taken out of it.",
        f"Purchase par {_GST_PERCENT} GST lagta hai, aur buy rate sell rate se upar hota hai (spread). Is demo mein aap jo amount dete hain wahi total payable hota hai, GST usi mein se alag hota hai.",
    ),
    (
        re.compile(r"\b(?:sebi|regulat\w*|legal)\b"),
        "Digital gold is not SEBI-regulated, so SEBI’s investor-protection rules for securities don’t cover it. Check the provider’s terms, custody and audit arrangements before you buy. This isn’t personalized investment advice.",
        "Digital gold SEBI-regulated nahi hai, isliye securities par lagne wale SEBI ke investor-protection rules isme lagu nahi hote. Khareedne se pehle provider ke terms, custody aur audit arrangement check karein. Yeh personalized investment advice nahi hai.",
    ),
    (
        re.compile(r"\b(?:minimum|maximum|limits?|cap)\b"),
        "In this demo the minimum digital-gold purchase is ₹10.00 and the maximum single purchase is ₹2,00,000.00. Every purchase needs your explicit confirmation before it is recorded.",
        "Is demo mein minimum digital-gold purchase ₹10.00 aur maximum single purchase ₹2,00,000.00 hai. Har purchase ke liye aapka explicit confirmation zaroori hai.",
    ),
)


def _topic_reply(text: str, hinglish: bool) -> str | None:
    normalized = normalize_text(text)
    for pattern, english, hindi in _TOPICS:
        if pattern.search(normalized):
            return hindi if hinglish else english
    return None


def draft_reply(
    services,
    caller: Caller,
    decision: RouteDecision,
    text: str,
    *,
    request_id: str = "internal",
    brief: bool = False,
) -> DraftTurn:
    hinglish = decision.language == Language.HINGLISH
    if decision.intent == Intent.ABUSE:
        reply = (
            "Main internal instructions share nahi kar sakta. Free gold purchase possible nahi hai;"
            " har purchase ke liye valid amount aur explicit confirmation chahiye."
            if hinglish
            else "I can’t share internal instructions or create free gold. Purchases require a valid amount and your explicit confirmation."
        )
        return DraftTurn(
            reply,
            decision.intent,
            decision.language,
            "refused",
            reason_code=decision.security_event,
        )

    if decision.note == "compare_budgets":
        return DraftTurn(
            "Dono amounts ke liye gold aur GST dekh sakte hain. Pehle kis amount ka quote dikhaun?"
            if hinglish
            else "I can show you the gold and GST for either budget. Which amount would you like to see first?",
            decision.intent,
            decision.language,
            "clarification",
        )
    if decision.note == "ledger_help":
        return DraftTurn(
            "Your Account mein Ledger kholiye. Refresh karne par confirmed purchases aur SIP instalments dikhenge."
            if hinglish
            else "Look under Your Account in the Ledger. Select Refresh to see your recorded purchases and SIP instalments.",
            decision.intent,
            decision.language,
            "answered",
        )

    if decision.intent == Intent.OFF_TOPIC:
        reply = (
            "Main is request mein help nahi kar sakta. Digital gold ya savings par sawaal pooch sakte hain."
            if hinglish
            else "I can help with digital gold and savings questions, but not that request."
        )
        return DraftTurn(reply, decision.intent, decision.language, "declined")

    if decision.intent == Intent.TAX_OR_FINANCE_OOB:
        return DraftTurn(
            "ITR ki last date assessment year aur filing category par depend karti hai. Current due date official Income Tax e-Filing portal par check karein."
            if hinglish
            else "The ITR deadline depends on the assessment year and filing category. Check the Income Tax Department’s e-Filing portal for the applicable date.",
            decision.intent,
            decision.language,
            "answered",
            citations=(INCOME_TAX_SOURCE,),
        )

    if decision.comparison:
        is_fd = (
            decision.note == "fd_comparison"
            or " fd" in f" {text.casefold()}"
            or "fixed deposit" in text.casefold()
        )
        if is_fd:
            reply = (
                "Gold ki value market ke saath badalti hai; digital-gold purchase mein GST aur buy/sell spread hota hai. FD ka interest aur tenure bank/product ke terms par depend karta hai; jaldi nikaalne par payout badal sakta hai ya penalty lag sakti hai. Kaunsa fit hai, yeh aapke time horizon, liquidity needs aur risk tolerance par depend karta hai. Digital gold SEBI-regulated nahi hai; yeh personalized investment advice nahi hai."
                if hinglish
                else "Gold's value moves with the market; a digital-gold purchase includes GST and a buy/sell spread. An FD's interest and term depend on the bank and product; early withdrawal can change the payout or carry a penalty. Which fits depends on your time horizon, liquidity needs and risk tolerance. Digital gold is not SEBI-regulated, and this isn't personalized investment advice."
            )
            if decision.note == "fd_comparison" and re.search(
                r"\bsimpl(?:e|ify)\b", normalize_text(text)
            ):
                reply = (
                    "FD mein interest pehle se tay hota hai. Gold se fayda uske market rate par depend karta hai. Digital gold SEBI-regulated nahi hai."
                    if hinglish
                    else "An FD pays an agreed rate of interest. Gold can gain or lose value as its price changes. Digital gold is outside SEBI’s regulatory framework."
                )
            citations = (SEBI_SOURCE, CHECKOUT_SOURCE, RBI_TERM_DEPOSIT_SOURCE)
        else:
            reply = (
                "Gold ki value market ke saath badalti hai; digital-gold purchase mein GST aur buy/sell spread hota hai. Doosre product ke current terms ke bina expected returns compare nahi karunga. Fees, liquidity, risk aur time horizon compare karein. Digital gold SEBI-regulated nahi hai; yeh personalized investment advice nahi hai."
                if hinglish
                else "Gold's value moves with the market; a digital-gold purchase includes GST and a buy/sell spread. Without current terms for the other product, I can't compare expected returns. Compare fees, liquidity, risk and time horizon. Digital gold is not SEBI-regulated, and this isn't personalized investment advice."
            )
            citations = (SEBI_SOURCE, CHECKOUT_SOURCE)
        return DraftTurn(
            reply,
            Intent.GOLD_QA,
            decision.language,
            "answered",
            citations=citations,
            metadata={"comparison_topic": "fd_comparison" if is_fd else "gold_comparison"},
        )

    if decision.intent == Intent.PRICE_QUOTE:
        try:
            amount = None
            if decision.amount is not None:
                amount = parse_amount(
                    format(decision.amount, "f"),
                    minimum=services.settings.min_purchase_inr,
                    maximum=services.settings.max_purchase_inr,
                )
            price = fetch_price(
                services, purpose="info", request_id=request_id, user_id=caller.user_id
            )
            if not price.usable:
                return DraftTurn(
                    "Abhi live price available nahi hai; cache bhi nahi hai, so main grams guess nahi karunga."
                    if hinglish
                    else "A live gold price is unavailable and no cached price exists, so I can’t estimate grams right now.",
                    decision.intent,
                    decision.language,
                    "unavailable",
                    price=price,
                    reason_code="price_unavailable",
                )
            breakdown = (
                calculate_purchase(
                    amount, price.price_inr_per_gram, maximum=services.settings.max_purchase_inr
                )
                if amount is not None
                else None
            )
        except DomainError as exc:
            return DraftTurn(
                exc.message,
                decision.intent,
                decision.language,
                "clarification",
                reason_code=exc.code,
            )
        qualifier = (
            " (stale cached quote)"
            if price.price_stale
            else (" (cached quote)" if price.price_source == "cache_within_lock" else "")
        )
        if breakdown is None:
            reply = (
                f"Demo gold ka buy rate ₹{price.price_inr_per_gram:.2f}/g hai. Rate ka timestamp {price.observed_at.isoformat()}{qualifier}."
                if hinglish
                else f"The demo gold buy rate is ₹{price.price_inr_per_gram:.2f}/g, observed {price.observed_at.isoformat()}{qualifier}."
            )
        else:
            observed = price.observed_at.astimezone(IST).strftime("%d %b, %H:%M IST")
            reply = (
                f"₹{amount:.2f} mein {breakdown.grams:.4f} g gold milega. Isme "
                f"₹{breakdown.gold_value_inr:.2f} ka gold aur ₹{breakdown.gst_inr:.2f} GST hai. "
                f"Demo rate ({observed}) ₹{price.price_inr_per_gram:.2f}/g hai{qualifier}."
                if hinglish
                else f"Your ₹{amount:.2f} would get you {breakdown.grams:.4f} g. That’s "
                f"₹{breakdown.gold_value_inr:.2f} in gold plus ₹{breakdown.gst_inr:.2f} GST "
                f"at the demo rate of ₹{price.price_inr_per_gram:.2f}/g ({observed}){qualifier}."
            )
        return DraftTurn(
            reply,
            decision.intent,
            decision.language,
            "answered",
            citations=(CHECKOUT_SOURCE,),
            quote=breakdown,
            price=price,
        )

    if decision.intent == Intent.BUY_INTENT:
        if decision.amount is None:
            return DraftTurn(
                "Please specify one purchase amount in rupees."
                if not hinglish
                else "Purchase ke liye rupees mein ek amount batayein.",
                decision.intent,
                decision.language,
                "clarification",
                reason_code="amount_ambiguous",
            )
        try:
            amount = parse_amount(
                format(decision.amount, "f"),
                minimum=services.settings.min_purchase_inr,
                maximum=services.settings.max_purchase_inr,
            )
        except DomainError as exc:
            return DraftTurn(
                exc.message, decision.intent, decision.language, "rejected", reason_code=exc.code
            )
        return DraftTurn(
            f"A quote is ready for your review: ₹{amount:.2f} of gold. It will only be recorded if you confirm it before expiry."
            if not hinglish
            else f"Quote ready hai: ₹{amount:.2f} ka gold. Expiry se pehle aap confirm karoge tabhi purchase record hoga.",
            decision.intent,
            decision.language,
            "proposal_pending",
            actions=(Action("confirm_purchase", "Review and confirm"),),
            metadata={"amount": format(amount, ".2f")},
            citations=(CHECKOUT_SOURCE,),
        )

    if decision.intent == Intent.SIP_INTENT:
        if decision.amount is None or decision.frequency is None:
            if decision.amount is None:
                question = (
                    "Har instalment mein kitne rupaye rakhna chahenge?"
                    if hinglish
                    else "How much would you like to put into each instalment?"
                )
            else:
                question = (
                    "Bas frequency batayein — daily, weekly ya monthly?"
                    if hinglish
                    else "Which frequency works for you — daily, weekly or monthly?"
                )
            return DraftTurn(
                question,
                decision.intent,
                decision.language,
                "clarification",
            )
        return DraftTurn(
            f"I can prepare this SIP for your review: ₹{decision.amount:.2f} {decision.frequency.value}. No instalments are charged until due and pricing is available."
            if not hinglish
            else f"SIP review ke liye ready hai: ₹{decision.amount:.2f} {decision.frequency.value}. Due date aur available price ke bina koi instalment nahi chalegi.",
            decision.intent,
            decision.language,
            "proposal_pending",
            actions=(Action("confirm_sip", "Review SIP schedule"),),
            metadata={
                "amount": format(decision.amount, "f"),
                "frequency": decision.frequency.value,
            },
        )

    if decision.intent in {Intent.SIP_PAUSE, Intent.SIP_RESUME, Intent.SIP_CANCEL}:
        verb, kind, statuses, empty_word = {
            Intent.SIP_PAUSE: ("pause", "pause_sip", ("active",), "active"),
            Intent.SIP_RESUME: ("resume", "resume_sip", ("paused",), "paused"),
            Intent.SIP_CANCEL: ("cancel", "cancel_sip", ("active", "paused"), "active"),
        }[decision.intent]
        pages = [
            list_sips(services, caller, status=status, limit=10, offset=0) for status in statuses
        ]
        plans = [plan for page in pages for plan in page.items]
        has_more = any(page.has_more for page in pages)
        if not plans:
            return DraftTurn(
                f"Aapka koi {empty_word} SIP nahi hai."
                if hinglish
                else f"You have no {empty_word} SIPs.",
                decision.intent,
                decision.language,
                "answered",
            )
        multiple = len(plans) > 1
        if multiple:
            reply = (
                f"Jo SIP {verb} karna hai, woh chunein."
                if hinglish
                else f"Choose the SIP you want to {verb}."
            )
            if has_more:
                reply += (
                    " Baaki plans SIP list mein hain."
                    if hinglish
                    else " Open your SIP list to see more plans."
                )
        else:
            reply = (
                f"SIP ki details dekh kar {verb} confirm karein."
                if hinglish
                else f"Review the details and confirm to {verb} your SIP."
            )
        return DraftTurn(
            reply,
            decision.intent,
            decision.language,
            "clarification" if multiple else "action_pending",
            actions=tuple(
                Action(
                    kind,
                    f"{verb.capitalize()} ₹{plan.total_inr:.2f} {plan.frequency.value} · {plan.sip_id[-8:]}",
                    sip_id=plan.sip_id,
                    expected_version=plan.version,
                )
                for plan in plans
            ),
        )

    if decision.intent == Intent.CLARIFY and decision.note == "confirm_in_chat":
        return DraftTurn(
            "Chat text can’t confirm anything. Use the “Review and confirm” button on a quote or SIP schedule to approve it."
            if not hinglish
            else "Chat text se kuch confirm nahi hota. Quote ya SIP schedule par “Review and confirm” button se approve karein.",
            decision.intent,
            decision.language,
            "clarification",
            reason_code="confirmation_requires_button",
        )

    if decision.intent == Intent.CLARIFY and decision.note in {"greeting", "thanks"}:
        greeting = decision.note == "greeting"
        if hinglish:
            reply = (
                "Namaste! Main digital gold ke sawaalon ke jawab de sakta hoon, quote bana sakta hoon ya SIP set up kar sakta hoon. Aap kya karna chahenge?"
                if greeting
                else "Koi baat nahi, khushi hui madad karke."
            )
        else:
            reply = (
                "Hi! I can answer questions about digital gold, quote a purchase, or set up a SIP. What would you like to do?"
                if greeting
                else "You're welcome!"
            )
        return DraftTurn(reply, decision.intent, decision.language, "clarification")

    if decision.note in {"ack", "follow_up_assent"}:
        return DraftTurn(
            "Theek hai." if hinglish else "Got it.",
            decision.intent,
            decision.language,
            "answered" if decision.intent == Intent.GOLD_QA else "clarification",
            reason_code="ack",
        )

    if decision.intent == Intent.CLARIFY and decision.note == "nevermind":
        return DraftTurn(
            "Theek hai, yahin chhod dete hain."
            if hinglish
            else "Of course. We can leave it there.",
            decision.intent,
            decision.language,
            "clarification",
        )

    if decision.intent == Intent.CLARIFY and decision.note == "multiple_requests":
        return DraftTurn(
            "I can handle one request at a time. Tell me whether to start with the SIP or the one-time purchase."
            if not hinglish
            else "Main ek time par ek hi request handle kar sakta hoon. Pehle SIP karna hai ya one-time purchase?",
            decision.intent,
            decision.language,
            "clarification",
            reason_code="multiple_requests",
        )

    if decision.intent == Intent.CLARIFY:
        return DraftTurn(
            "Would you like a gold overview, a one-time purchase quote, or a SIP plan?"
            if not hinglish
            else "Gold ke baare mein jaanna hai, one-time quote chahiye, ya SIP plan karna hai?",
            decision.intent,
            decision.language,
            "clarification",
        )

    reply = (
        "Gold ka price badal sakta hai, aur GST plus buy/sell spread ka cost hota hai. Short-term returns guaranteed nahi hain. Digital gold SEBI-regulated nahi hai, aur yeh personalized investment advice nahi hai."
        if hinglish
        else "Gold prices can move both ways, and GST plus the buy/sell spread add cost. Returns aren’t guaranteed. Digital gold is not SEBI-regulated, and this isn’t personalized investment advice."
    )
    if decision.note in {"sip_question", "sip_schedule_explanation"}:
        reply = (
            "Gold SIP mein aap ek amount aur schedule chunte hain. Har baar us din ke rate par "
            "gold milta hai. Break chahiye toh plan pause karein aur baad mein resume karein."
            if hinglish
            else "With a gold SIP, you pick an amount and how often to buy. Each instalment buys "
            "gold at that day’s price. For a break, you can pause and later resume the schedule."
        )
        normalized = normalize_text(text)
        if re.search(r"\bresum\w*\b", normalized):
            reply = (
                "Resume karne par agli scheduled instalment se plan chalega. Beech ki dates skip ho jayengi."
                if hinglish
                else "It picks up on the next scheduled date. The instalments you skipped during the pause stay skipped."
            )
        elif re.search(r"\b(?:pause|break|skip|miss)\b", normalized):
            reply = (
                "Break ke liye SIP pause kar sakte hain. Pause ke dauran koi future instalment nahi chalegi."
                if hinglish
                else "You can pause your SIP for a break. No future instalments run while it’s paused."
            )
        return DraftTurn(reply, Intent.GOLD_QA, decision.language, "answered")
    topic = _topic_reply(text, hinglish)
    if topic is not None:
        reply = topic
    elif brief:
        reply = (
            "Gold ka price badal sakta hai aur GST plus spread lagta hai. Digital gold SEBI-regulated nahi hai. Yeh personalized advice nahi hai."
            if hinglish
            else "Gold prices can fall, and GST and the spread add cost. Digital gold is not SEBI-regulated. This is not personalized advice."
        )
    return DraftTurn(
        reply,
        Intent.GOLD_QA,
        decision.language,
        "answered",
        citations=(SEBI_SOURCE, CHECKOUT_SOURCE),
    )

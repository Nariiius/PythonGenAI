"""Approved facts a model may use when it composes an answer.

Everything the assistant may state as fact lives here. The model is told to use only
these facts, and ``answer_guard`` rejects replies that bring in numbers they do not contain.
"""

from __future__ import annotations

from ..domain.money import GST_DIVISOR

GST_PERCENT = f"{(GST_DIVISOR - 1) * 100:.0f}"

FACTS: tuple[tuple[str, str], ...] = (
    (
        "gst",
        f"A digital-gold purchase carries {GST_PERCENT}% GST. In this demo the amount the user enters is "
        "the total they pay and GST is taken out of it: a total of Rs 500.00 is Rs 485.44 of "
        "gold plus Rs 14.56 GST.",
    ),
    (
        "spread",
        "Providers quote a buy rate above the sell rate. The gap is the spread and it is a cost, "
        "so selling soon after buying usually returns less than was paid.",
    ),
    (
        "regulation",
        "Digital gold is not regulated by SEBI as a security or commodity derivative, so SEBI's "
        "investor-protection framework does not apply to it. Check the provider's terms on "
        "custody, audits and redemption.",
    ),
    (
        "risk",
        "Gold prices move both ways and can stay flat or fall for long periods. Past returns do "
        "not predict future returns. Returns are never guaranteed.",
    ),
    (
        "role",
        "People hold gold to diversify and as a hedge against inflation, but it pays no "
        "interest or dividends. Whether it suits someone depends on their goals, time horizon "
        "and risk tolerance.",
    ),
    (
        "fd",
        "A bank fixed deposit pays an interest rate fixed in the deposit contract for a fixed "
        "tenure, and premature withdrawal can carry a penalty. Gold has no fixed return; its "
        "value follows the market. They differ in risk, liquidity and costs.",
    ),
    (
        "sip",
        "A gold SIP buys a fixed rupee amount daily, weekly or monthly at the price on each due "
        "date. Pausing stops future instalments. Resuming a paused plan schedules the next future "
        "instalment without catching up missed dates. Cancelling ends that plan permanently. "
        "To save again after cancellation, create a new plan. These are demo scheduling rules. "
        "A monthly SIP anchored to the 31st runs on the "
        "last day of shorter months.",
    ),
    (
        "limits",
        "In this demo the minimum purchase is Rs 10 and the maximum single purchase is "
        "Rs 200000. Every purchase needs the user's explicit confirmation before it is recorded.",
    ),
    (
        "price",
        "The gold rate in this demo is a configured value, not a live market quote. Prices are "
        "held in a five-minute cache (not refreshed from a live market feed), and if the price is "
        "unavailable and the cache has expired, purchases are refused.",
    ),
    (
        "history",
        "Confirmed purchases and SIP instalments appear in the Ledger under Your Account "
        "(click Refresh to update), and active or paused plans appear under SIPs.",
    ),
    (
        "scope",
        "This demo supports buying gold and recurring SIPs only. It has no sell or withdrawal "
        "flow. It cannot give tax advice, predict prices or recommend that a person buy.",
    ),
)


def fact_texts() -> list[str]:
    return [f"{key}: {text}" for key, text in FACTS]

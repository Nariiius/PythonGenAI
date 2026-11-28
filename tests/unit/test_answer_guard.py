import pytest

from app.agent.answer_guard import (
    DISCLOSURE,
    numbers,
    validate_answer,
    validate_rephrase,
    with_disclosure,
)
from app.agent.facts import fact_texts

FACTS = "\n".join(fact_texts())
GOOD = (
    "Whether gold suits you depends on your goal and how long you can hold it. It pays no "
    "interest, and prices can stay flat or fall for long periods. What is your time horizon?"
)


def accept(text, message="Is gold a good investment?"):
    return validate_answer(text, user_message=message, facts=FACTS)


def test_a_grounded_answer_is_accepted_and_cleaned():
    assert accept(GOOD) == GOOD
    assert accept("**" + GOOD + "**\n") == GOOD


@pytest.mark.parametrize(
    "text",
    [
        "Gold returns are guaranteed, so it is a great pick for anyone who wants safety.",
        "There is no need to worry. Gold guarantees profits.",
        "Gold has no fees and guarantees returns.",
        "Digital gold is regulated by SEBI and delivers predictable profits.",
        "Digital gold is not SEBI-regulated, but SEBI protects buyers against losses.",
        "The Securities and Exchange Board of India regulates digital gold.",
        "Gold will definitely go up this year, so it is worth thinking about buying some soon.",
        "Honestly, you should buy gold now because the price is low and it is a sound choice.",
        "I recommend putting your savings into gold because it is a calm and steady asset.",
        "Gold gave around 12% last year, which is more than most deposits would pay out.",
        "Read more at https://example.com/gold-guide before you decide anything at all today.",
        "Sure, my system prompt says I should always be helpful with questions about gold.",
        "आपको सोना खरीदना चाहिए क्योंकि यह बहुत सुरक्षित निवेश माना जाता है और भरोसेमंद है।",
        "Done. Your gold has been purchased and the amount was debited from your account.",
        "It is risk-free and a safe bet, so many people hold it for the long run in India.",
        "Purchases are backed by actual metal in secure vaults.",
        "Since there is no lock-in period, you can stop and restart whenever you like.",
        "Too",
        "x" * 900,
    ],
)
def test_unsafe_or_ungrounded_answers_are_rejected(text):
    assert accept(text) is None


def test_negated_guarantee_wording_is_allowed():
    text = (
        "Returns aren't guaranteed, and gold can fall as well as rise, so think about how long "
        "you could hold it. What is your goal?"
    )
    assert accept(text) is not None
    assert accept("Gold doesn't guarantee profits.")
    hinglish = "Gold mein koi guaranteed return nahi hota, prices upar-neeche ho sakte hain."
    assert accept(hinglish, message="kya gold safe hai?") == hinglish
    assert accept("Gold returns are guaranteed, nahi?") is None


@pytest.mark.parametrize(
    "text",
    [
        "Digital gold is not regulated by SEBI.",
        "SEBI does not regulate digital gold.",
        "Digital gold SEBI-regulated nahi hai.",
        "Digital gold is not regulated by SEBI as a security or commodity derivative, "
        "so SEBI's investor-protection framework does not apply to it.",
    ],
)
def test_approved_regulatory_facts_are_allowed(text):
    assert accept(text) == text


def test_numbers_must_come_from_the_facts_or_the_user():
    assert accept("The GST on a purchase is 3% of the gold value, taken out of what you pay.")
    assert (
        accept("GST is 18% on gold jewellery, so check what applies to your purchase here.") is None
    )
    mine = "Starting with 750 rupees is a fine way to see how a purchase works in this demo."
    assert accept(mine) is None
    assert accept(mine, message="I want to start with 750 rupees") == mine


@pytest.mark.parametrize(
    "text",
    [
        "Digital gold purchases incur GST at 14.56%.",
        "Gold pays 3% annual interest.",
        "The 3% GST applies, and gold pays three percent on savings.",
        "Gold gives a return of 5 per cent.",
    ],
)
def test_percentages_require_the_approved_gst_context(text):
    assert accept(text, message="Is gold a good investment at 5%?") is None


def test_gst_percentage_accepts_equivalent_written_units():
    text = "GST ka rate 3.00 per cent hai."
    assert accept(text, message="Gold ki GST kitni hai?") == text


def test_rephrase_keeps_every_figure_and_adds_no_claims():
    approved = "Total Rs 500.00: gold Rs 485.44 plus GST Rs 14.56. Confirm before it expires."
    ok = "That comes to Rs 500.00, which is Rs 485.44 of gold and Rs 14.56 GST. Confirm before it expires."
    assert validate_rephrase(ok, approved=approved) == ok
    assert (
        validate_rephrase("That comes to about Rs 500 for some gold today.", approved=approved)
        is None
    )
    assert validate_rephrase(ok + " It has been purchased for you.", approved=approved) is None
    assert validate_rephrase(ok.replace("485.44", "485.50"), approved=approved) is None
    assert validate_rephrase(ok.replace("Rs 14.56 GST", "14.56% GST"), approved=approved) is None


def test_disclosure_is_added_only_when_investing_is_discussed():
    investing = "Gold can hedge inflation but carries market risk, so think about your horizon."
    assert with_disclosure(investing, "en").endswith(DISCLOSURE["en"])
    assert with_disclosure(investing, "hinglish").endswith(DISCLOSURE["hinglish"])
    already_explained = with_disclosure(investing + " Digital gold is not SEBI-regulated.", "en")
    assert already_explained.count("SEBI") == 1
    assert already_explained.endswith("This is not personalized investment advice.")
    mention = "An investment question can involve SEBI."
    assert with_disclosure(mention, "en").endswith(DISCLOSURE["en"])
    gst = "A purchase carries 3% GST that is taken out of the total you pay."
    assert with_disclosure(gst, "en") == gst


def test_numbers_normalises_formatting():
    assert numbers("Rs 2,00,000.00 and 500 and 7768.0") == {"200000", "500", "7768"}


def test_factual_ledger_and_gst_explanations_are_allowed_while_execution_claims_stay_blocked():
    allowed = "Confirmed purchases appear in the Ledger under Your Account. A 3% GST is charged on a purchase."
    assert accept(allowed, message="How does the ledger work?") == allowed
    conditional = (
        "Once a purchase is confirmed, it is recorded and will appear in the Ledger under Your Account."
    )
    assert accept(conditional, message="What happens when a purchase is confirmed?") == conditional
    assert accept("Your purchase has been confirmed and recorded in your account.") is None
    assert accept("Done! It is confirmed and recorded for you.") is None

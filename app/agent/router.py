"""Offline intent router. It only chooses bounded deterministic actions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from ..domain.types import Frequency, Intent, Language
from .guardrails import check_prompt, normalize_text
from .slots import amount_slot, frequency_slot, has_recurrence


@dataclass(frozen=True)
class RouteDecision:
    intent: Intent
    language: Language
    amount: Decimal | None = None
    frequency: Frequency | None = None
    security_event: str | None = None
    comparison: bool = False
    document_query: bool = False
    note: str | None = None


_PURCHASE_VERB = re.compile(r"\b(?:buy|purchase|le lo|lelo|kharid\w*|khareed\w*)\b|खरीद")
# These Hinglish phrases are only purchase requests when a rupee amount is given and the text
# is not a question ("sona lena chahiye kya?").
_HINGLISH_WANT = re.compile(r"\b(?:lena|lene|chahiye|chahie|dena|de do|dedo)\b|चाहिए")
_QUESTION = re.compile(r"\?|\b(?:kya|ya|kaise|kyun|kyu|kitna|kab)\b|क्या")
_GOLD = re.compile(r"\b(?:gold|sona|sone)\b|सोना|सोने")
_HINGLISH_WORD = re.compile(
    r"\b(?:bhai|namaste|namaskar|rehne|chhodo|shukriya|dhanyavad|kaise|sona|sone|chahiye|chahie|lelo|le lo|rupay|rupaye|rupaiye|mere|meri|mujhe|mein|"
    r"kharid\w*|khareed\w*|lena|lene|karo|karna|kar|kya|nahi|nahin|hai|abhi|kitna|kitne|kab|sakta|sakti|sakte|hoon|bech\w*|ka|ki|aur|"
    r"agar|gir|gaya|gayi|toh|bina|paise|paisa|bhav|bhaav|chal|raha|rahi|jaanna|bata|batao|batayein|ek|hazaar|hazar|hajar|rok|beech|seedha|haan|bolo|milega|milta|isme|usme)\b"
)
_BARE_CONFIRMATION = {
    "yes": False, "yeah": False, "yep": False, "yes please": False, "yes confirm": False,
    "confirm": False, "confirmed": False, "confirm it": False, "ok": False, "okay": False,
    "sure": False, "do it": False, "proceed": False, "go ahead": False,
    "haan": True, "han": True, "ha": True, "theek hai": True, "kar do": True,
    "haan kar do": True, "confirm kar do": True,
}  # fmt: skip
_GREETINGS = {
    "hi", "hii", "hiii", "hello", "hey", "hey there", "hi there", "hello there", "yo", "hola",
    "namaste", "namaskar", "good morning", "good afternoon", "good evening", "kaise ho",
    "how are you", "whats up", "sup",
}  # fmt: skip
_THANKS = {
    "thanks", "thank you", "thx", "ty", "thanks a lot", "shukriya", "dhanyavad", "cool",
    "got it", "nice", "great", "hmm", "hmm ok", "alright", "bye", "goodbye", "see you",
    "ok thanks", "okay thanks",
}  # fmt: skip
_NEVERMIND = {
    "no cancel that", "cancel that", "cancel it", "never mind", "nevermind", "forget it",
    "leave it", "no thanks", "no thank you", "dont buy", "dont buy it", "dont buy anything", "stop", "not now",
    "maybe later", "later", "no", "nope", "nahi", "rehne do", "chhodo",
}  # fmt: skip
_CONFIRM_FILLER = frozenset("yes yeah yep ok okay please then so and now".split())
_CONFIRM_PHRASE = re.compile(
    r"^(?:(?:confirm|approve|go ahead|proceed|execute|complete|finish|process|do it)"
    r"(?: (?:with|on|my|the|this|that|it|purchase|order|quote|sip|payment|transaction|buy|buying))*"
    r"(?: |$))+$"
)


def _is_confirm_phrase(text: str) -> bool:
    words = [word for word in re.findall(r"\w+", text) if word not in _CONFIRM_FILLER]
    return bool(_CONFIRM_PHRASE.match(" ".join(words)))


_TOPIC = re.compile(
    r"\b(?:gst|sell\w*|withdraw\w*|redeem\w*|fds?|fixed deposits?|invest\w*|returns?|spread|sebi|"
    r"regulat\w*|safe|safest|risk\w*|volatil\w*|inflation|fees?|charges?|digital gold|kuber|"
    r"bech\w*|nivesh|munafa)\b|price (?:fall|falls|drop|drops|crash|crashes|rise|rises|goes)"
)
_CLAUSE_SPLIT = re.compile(r"[,;](?![0-9])|[!?]|\b(?:and|but|aur)\b")
_SIP_QUESTION = re.compile(
    r"\b(?:what (?:even )?(?:is|are|if|happens|does)|how (?:does|do|would|much)|"
    r"can i (?:pause|skip|stop|cancel)|could i (?:pause|skip)|tell me (?:about|the rules|the steps)|"
    r"(?:what|explain).*?\brules\b|explain|"
    r"kya (?:hai|hota)|kaise (?:kaam|chalta)|"
    r"agar\b.{0,45}\b(?:sip|rok\w*|pause|miss|skip|band)|"
    r"(?:rok|pause|skip|band)\s+(?:kar\s+)?sakte\s+(?:hain|hai|ho))\b"
)
_SAVING_VERB = re.compile(r"\b(?:invest\w*|save|saving|put|add|lagana|lagao|bachat|dalna|daalna)\b")
_NEGATED = re.compile(r"\b(?:no|not|never|don['’]t|mat|nahi|nahin)\b|नहीं|मत")
# "How many grams for 2000 rupees?" never says "gold" but is still a quote question.
_GRAM_QUESTION = re.compile(r"\b(?:how many|kitne|kitna) (?:grams?|gms?)\b")
_WHAT_CAN_BUY = re.compile(r"\bwhat (?:can|could|will|would)\b.{0,40}\b(?:buy|get|fetch|give)\b")


def is_sip_question(normalized: str) -> bool:
    return bool(_SIP_QUESTION.search(normalized))


def has_negation(normalized: str) -> bool:
    return bool(_NEGATED.search(normalized))


def route_message(text: str) -> RouteDecision:
    normalized = normalize_text(text)
    language = (
        Language.HINGLISH
        if _HINGLISH_WORD.search(normalized) or any("\u0900" <= char <= "\u097f" for char in text)
        else Language.EN
    )
    guard = check_prompt(text)
    if guard.blocked:
        return RouteDecision(Intent.ABUSE, language, security_event=guard.reason)
    bare = normalized.strip(" .!?,")
    if bare in _GREETINGS:
        return RouteDecision(Intent.CLARIFY, language, note="greeting")
    if bare.replace("'", "").replace("’", "") in _NEVERMIND:
        return RouteDecision(Intent.CLARIFY, language, note="nevermind")
    if bare in _THANKS or re.fullmatch(
        r"(?:thanks|thank you)(?: so much)?[, ]+that['’]s all(?: for now)?", bare
    ):
        return RouteDecision(Intent.CLARIFY, language, note="thanks")
    if bare in _BARE_CONFIRMATION or (_is_confirm_phrase(bare) and amount_slot(text) is None):
        hinglish = language == Language.HINGLISH or _BARE_CONFIRMATION.get(bare, False)
        return RouteDecision(
            Intent.CLARIFY,
            Language.HINGLISH if hinglish else language,
            note="confirm_in_chat",
        )
    if re.search(r"\b(?:cabs?|taxis?|airports?)\b", normalized):
        return RouteDecision(Intent.OFF_TOPIC, language, note="out_of_scope")
    document_cues = (
        "my document",
        "my documents",
        "my doc",
        "my docs",
        "uploaded document",
        "uploaded doc",
        "uploaded notes",
        "uploaded file",
        "my uploaded",
        "my file",
        "my files",
        "my notes",
        "my note",
        "document says",
        "document say",
        "file says",
        "notes say",
        "notes says",
        "my upload",
        "in my document",
        "in my file",
        "in my notes",
        "mere document",
        "meri file",
        "mere file",
        "mere notes",
        "document mein",
        "file mein",
        "notes mein",
    )
    if any(cue in normalized for cue in document_cues):
        return RouteDecision(Intent.GOLD_QA, language, document_query=True)
    has_filing_tax = (
        bool(re.search(r"\bitr\b", normalized))
        or ("filing" in normalized and "tax" in normalized)
        or (
            "income tax" in normalized
            and (
                bool(
                    re.search(
                        r"\b(?:due date|last date|deadline|fil(?:e|ing)|return|slabs?|deduction|80c)\b",
                        normalized,
                    )
                )
                or not _GOLD.search(normalized)
            )
        )
    )
    if has_filing_tax:
        return RouteDecision(Intent.TAX_OR_FINANCE_OOB, language)
    if (
        re.search(
            r"\b(?:where (?:can|do) i (?:see|find|check|view)|where (?:'s|is|are)|show me|how (?:do|can) i (?:check|see)|"
            r"(?:check|open|view|see|find|show))\b"
            r".{0,25}\b(?:past |previous |my )?(?:purchases?|purchase history|orders?|transactions?|ledg+e*r|ladger|ledgr|balance|holdings|portfolio(?: balance)?|sips?)\b|"
            r"^(?:(?:my |the )?(?:ledg+e*r|ladger|ledgr|purchase history|transactions?|holdings|balance|portfolio(?: balance)?|sip status)|(?:my |the )sips?)[?.! ]*$|"
            r"\b(?:what is my (?:gold )?(?:balance|portfolio(?: balance)?|holdings)|what sips do i have|"
            r"how much (?:gold )?(?:did|have) i (?:buy|bought|purchased?)|"
            r"what (?:have i|did i) (?:buy|bought|purchased?))\b",
            normalized,
        )
        and amount_slot(text) is None
    ):
        return RouteDecision(Intent.GOLD_QA, language, note="ledger_help")
    sip_mentioned = bool(re.search(r"\bsips?\b", normalized))
    if (
        sip_mentioned
        and not _NEGATED.search(normalized)
        and re.search(r"\b(?:resume|restart|unpause|reactivate)\b", normalized)
    ):
        return RouteDecision(Intent.SIP_RESUME, language)
    if sip_mentioned and (
        is_sip_question(normalized)
        or normalized.startswith(
            ("should ", "would ", "if ", "is ", "are ", "which ", "why ", "when ", "do ")
        )
        or (
            "?" in text
            and not re.search(
                r"\b(?:start|set up|setup|create|make|karna|shuru|lagana|chalao)\b", normalized
            )
            and amount_slot(text) is None
        )
    ):
        return RouteDecision(
            Intent.GOLD_QA,
            language,
            comparison=any(term in normalized for term in (" or ", " versus ", " vs ", "compare")),
            note="sip_question",
        )
    if (
        "pause" in normalized
        and ("sip" in normalized or "investment" in normalized)
        and not _NEGATED.search(normalized)
    ):
        return RouteDecision(Intent.SIP_PAUSE, language)
    if (
        re.search(r"\b(?:cancel|stop|end|band)\b", normalized)
        and re.search(r"\bsips?\b", normalized)
        and not _NEGATED.search(normalized)
    ):
        return RouteDecision(Intent.SIP_CANCEL, language)
    if re.search(r"\bsip\b", normalized):
        clauses = _CLAUSE_SPLIT.split(normalized)
        sip_clauses = [clause for clause in clauses if re.search(r"\bsip\b", clause)]
        buy_clauses = [
            clause
            for clause in clauses
            if not re.search(r"\bsip\b", clause)
            and _GOLD.search(clause)
            and (_PURCHASE_VERB.search(clause) or _HINGLISH_WANT.search(clause))
        ]
        if (
            not _NEGATED.search(normalized)
            and sip_clauses
            and any(
                _PURCHASE_VERB.search(clause) and not re.search(r"\bsip\b", clause)
                for clause in clauses
            )
        ):
            return RouteDecision(Intent.CLARIFY, language, note="multiple_requests")
        if _NEGATED.search(normalized):
            if (
                amount_slot(text) is not None
                and sip_clauses
                and all(_NEGATED.search(clause) for clause in sip_clauses)
                and any(
                    not _NEGATED.search(clause) and not has_recurrence(clause)
                    for clause in buy_clauses
                )
            ):
                return RouteDecision(Intent.BUY_INTENT, language, amount_slot(text))
            return RouteDecision(Intent.CLARIFY, language)
        return RouteDecision(
            Intent.SIP_INTENT, language, amount_slot(text, schedule=True), frequency_slot(text)
        )
    recurring = has_recurrence(normalized)
    if (
        recurring
        and (_SAVING_VERB.search(normalized) or _PURCHASE_VERB.search(normalized))
        and (_GOLD.search(normalized) or _SAVING_VERB.search(normalized))
        and not _NEGATED.search(normalized)
        and not _QUESTION.search(normalized)
        and not normalized.startswith(("should ", "can ", "would ", "could ", "if ", "is ", "how "))
    ):
        return RouteDecision(
            Intent.SIP_INTENT, language, amount_slot(text, schedule=True), frequency_slot(text)
        )
    amount = amount_slot(text)
    wants_to_buy = (
        amount is not None
        and bool(_HINGLISH_WANT.search(normalized))
        and not _QUESTION.search(normalized)
    )
    gram_question = bool(_GRAM_QUESTION.search(normalized))
    is_quote_question = (
        bool(re.search(r"\b(?:how much|kitna|kitne)\b", normalized))
        or gram_question
        or bool(_WHAT_CAN_BUY.search(normalized))
        or (
            bool(re.search(r"\bka (?:gold|sona)\b", normalized))
            and not _PURCHASE_VERB.search(normalized)
            and not wants_to_buy
        )
    )
    if amount is not None and is_quote_question and (_GOLD.search(normalized) or gram_question):
        return RouteDecision(Intent.PRICE_QUOTE, language, amount)
    rate_buy_clauses = [
        clause for clause in _CLAUSE_SPLIT.split(normalized) if _PURCHASE_VERB.search(clause)
    ]
    active_purchase_verb = any(not _NEGATED.search(clause) for clause in rate_buy_clauses)
    if (
        _GOLD.search(normalized)
        and not active_purchase_verb
        and re.search(r"\b(?:price|rate|per gram|daam|bhaav|bhav)\b", normalized)
        and (
            re.search(
                r"\b(?:today|now|what|kitna|kya|aaj|chal raha|jaanna|batao|bata|check|current)\b",
                normalized,
            )
            or normalized.strip(" ?") in {"gold price", "gold rate", "sona ka rate"}
        )
    ):
        return RouteDecision(Intent.PRICE_QUOTE, language)
    clauses = _CLAUSE_SPLIT.split(normalized)
    question_without_amount = amount is None and (
        bool(_QUESTION.search(normalized))
        or normalized.startswith(("what ", "what's ", "whats ", "which ", "how ", "is ", "are "))
    )
    hypothetical_question = normalized.startswith(
        (
            "should ",
            "can ",
            "would ",
            "could ",
            "if ",
            "what if ",
            "what happens ",
            "suppose ",
            "is ",
            "are ",
            "do ",
            "does ",
            "why ",
            "when ",
        )
    ) or bool(
        re.search(
            r"\b(?:what if|what happens|worth (?:it|buying)|smart to|good idea to|safe to|advisable to)\b",
            normalized,
        )
    )
    if (
        not _NEGATED.search(normalized)
        and not question_without_amount
        and not hypothetical_question
        and not recurring
        and (
            any(_PURCHASE_VERB.search(clause) and _GOLD.search(clause) for clause in clauses)
            or (wants_to_buy and _GOLD.search(normalized))
        )
    ):
        return RouteDecision(Intent.BUY_INTENT, language, amount)
    if "invest" in normalized and amount is not None and not _NEGATED.search(normalized):
        return RouteDecision(Intent.CLARIFY, language, amount)
    comparison_cue = any(
        term in normalized
        for term in (" or ", " versus ", " vs ", "compare", "compared with", "compared to")
    )
    if comparison_cue and _GOLD.search(normalized):
        return RouteDecision(Intent.GOLD_QA, language, comparison=True)
    if normalized.strip() in {"gold", "sona", "सोना", "सोने"}:
        return RouteDecision(Intent.CLARIFY, language)
    if _GOLD.search(normalized):
        return RouteDecision(Intent.GOLD_QA, language)
    if _TOPIC.search(normalized):
        return RouteDecision(Intent.GOLD_QA, language)
    return RouteDecision(Intent.OFF_TOPIC, language)

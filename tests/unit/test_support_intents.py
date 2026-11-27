from app.domain.types import Intent
from app.infra import support


def test_support_context_recognises_every_chat_intent():
    assert {intent.value for intent in Intent} <= support._INTENTS

from datetime import UTC, datetime

from app.domain.serializers import turn_dict
from app.domain.types import Intent, Language, Turn


def test_turn_serializer_preserves_safe_proposal_metadata():
    turn = Turn(
        conversation_id="conversation-1",
        turn_id="turn-1",
        reply="Review this quote.",
        created_at=datetime(2026, 11, 27, tzinfo=UTC),
        language=Language.EN,
        intent=Intent.BUY_INTENT,
        model_mode="offline",
        outcome="proposal_pending",
        citations=(),
        actions=(),
        metadata={"proposal": {"proposal_id": "proposal-1"}},
    )
    assert turn_dict(turn)["proposal"] == {"proposal_id": "proposal-1"}

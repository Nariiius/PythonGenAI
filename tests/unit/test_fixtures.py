import json
from pathlib import Path

from app.agent.router import route_message

FIXTURES = Path(__file__).parents[1] / "fixtures"


def test_all_assignment_single_message_fixtures_have_the_expected_intent():
    cases = json.loads((FIXTURES / "single_messages.json").read_text(encoding="utf-8"))
    assert len(cases) == 16
    for case in cases:
        assert route_message(case["message"]).intent.value == case["intent"], case["id"]


def test_all_assignment_sequence_fixtures_have_a_routable_first_turn():
    cases = json.loads((FIXTURES / "sequences.json").read_text(encoding="utf-8"))
    assert len(cases) == 6
    for case in cases:
        assert route_message(case["messages"][0]).intent.value == case["intent"], case["id"]

import pytest

from app.agent.gemini import GeneratedText


class RecordingGenerator:
    def __init__(self):
        self.calls = []

    def answer(self, **kwargs):
        self.calls.append(kwargs)
        return GeneratedText(
            "Digital gold can be a hedge, but it carries market risk and no fixed return, "
            "so think about how long you could hold it.",
            "gemini-test",
        )


def test_private_document_answer_stays_local_and_deletion_erases_turn_and_replay(
    client, buyer_a, services
):
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={
            "title": "Aurora notes",
            "text": "Aurora retention fee is 17 rupees per gram.",
            "synthetic": True,
        },
    )
    assert uploaded.status_code == 201
    document_id = uploaded.json()["document_id"]
    generator = RecordingGenerator()
    services.text_generator = generator

    question = "What do my uploaded notes say about aurora retention fee?"
    headers = {**buyer_a, "Idempotency-Key": "private-doc-question-1"}
    answer = client.post("/chat", headers=headers, json={"message": question})
    assert answer.status_code == 200
    result = answer.json()
    assert "17 rupees per gram" in result["reply"]
    assert result["citations"][0]["source_id"] == document_id
    assert result["citations"][0]["url"] == f"/documents/{document_id}"
    assert result["model_mode"] == "offline"
    assert generator.calls == []

    conn = services.connect()
    try:
        link = conn.execute(
            "SELECT 1 FROM turn_documents WHERE turn_id=? AND document_id=?",
            (result["turn_id"], document_id),
        ).fetchone()
        safe_message = conn.execute(
            "SELECT message_safe FROM turns WHERE turn_id=?", (result["turn_id"],)
        ).fetchone()["message_safe"]
    finally:
        conn.close()
    assert link is not None
    assert question not in safe_message

    deleted = client.delete(
        f"/documents/{document_id}",
        headers={**buyer_a, "Idempotency-Key": "delete-private-doc-question-1"},
    )
    assert deleted.status_code == 200

    conn = services.connect()
    try:
        turn = conn.execute("SELECT 1 FROM turns WHERE turn_id=?", (result["turn_id"],)).fetchone()
        replay = conn.execute(
            """SELECT erased,response_json FROM idempotency_records
               WHERE operation='chat.turn'"""
        ).fetchone()
    finally:
        conn.close()
    assert turn is None
    assert replay["erased"] == 1
    assert replay["response_json"] is None

    repeated = client.post("/chat", headers=headers, json={"message": question})
    assert repeated.status_code == 410
    assert repeated.json()["error"]["code"] == "replay_erased"


def test_private_document_query_without_matches_is_local(client, buyer_a, services):
    generator = RecordingGenerator()
    services.text_generator = generator
    response = client.post(
        "/chat",
        headers=buyer_a,
        json={"message": "What do my uploaded notes say about an absent phrase?"},
    )
    assert response.status_code == 200
    assert "couldn't find a matching passage" in response.json()["reply"]
    assert response.json()["citations"] == []
    assert response.json()["model_mode"] == "offline"
    assert generator.calls == []


def test_general_gold_chat_cites_only_approved_public_sources(client, buyer_a, services):
    private_note = "SEBI digital gold products are not regulated; confidential buyer note."
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Private note", "text": private_note, "synthetic": True},
    )
    document_id = uploaded.json()["document_id"]
    generator = RecordingGenerator()
    services.text_generator = generator

    response = client.post(
        "/chat",
        headers=buyer_a,
        json={"message": "SEBI digital gold products are not regulated?"},
    )
    assert response.status_code == 200
    result = response.json()
    assert result["model_mode"] == "model_assisted"
    assert result["citations"]
    assert any(item["source_id"] == "sebi-digital-gold" for item in result["citations"])
    assert all(item["source_id"] != document_id for item in result["citations"])
    assert all(private_note not in item["excerpt"] for item in result["citations"])
    assert private_note not in str(generator.calls)


def test_inflight_document_reply_cannot_outlive_document_deletion(client, buyer_a, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from app.agent import service

    original = service._answer_document_query
    retrieved = Event()
    continue_chat = Event()

    def delayed(*args, **kwargs):
        answer, document_ids = original(*args, **kwargs)
        assert document_ids
        retrieved.set()
        assert continue_chat.wait(timeout=5)
        return answer, document_ids

    monkeypatch.setattr(service, "_answer_document_query", delayed)
    created = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Fixture", "text": "Crimson lighthouse", "synthetic": True},
    ).json()
    with ThreadPoolExecutor() as executor:
        result = executor.submit(
            client.post,
            "/chat",
            headers=buyer_a,
            json={"message": "What do my documents say about crimson lighthouse?"},
        )
        try:
            assert retrieved.wait(timeout=5)
            assert (
                client.delete(f"/documents/{created['document_id']}", headers=buyer_a).status_code
                == 200
            )
        finally:
            continue_chat.set()
        assert result.result(timeout=5).status_code == 410
    exported = client.get("/privacy/export", headers=buyer_a).json()
    assert all(not conversation["turns"] for conversation in exported["conversations"])


def test_expired_document_excerpts_are_hidden_before_sweep(client, buyer_a, services):
    from datetime import UTC, datetime

    from app.domain.clock import FixedClock

    services.clock = FixedClock(datetime(2027, 2, 1, tzinfo=UTC))
    services.settings.retention_days = 1
    services.settings.conversation_ttl_hours = 72
    created = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Fixture", "text": "Crimson lighthouse", "synthetic": True},
    )
    assert created.status_code == 201
    headers = {**buyer_a, "Idempotency-Key": "private-doc-expiry"}
    body = {"message": "What do my documents say about crimson lighthouse?"}
    first = client.post("/chat", headers=headers, json=body).json()
    assert "Crimson lighthouse" in first["reply"]
    services.clock.advance(days=1)
    assert client.post("/chat", headers=headers, json=body).status_code == 410
    conversation = first["conversation_id"]
    history = client.get(f"/conversations/{conversation}/turns", headers=buyer_a).json()
    assert history["items"] == []
    history = client.get("/privacy/export", headers=buyer_a).json()
    assert history["conversations"][0]["turns"] == []


@pytest.mark.parametrize(
    "question",
    [
        "what do my documents say about the diwali plan?",
        "check my notes for the Diwali plan",
        "what did I write in my notes about gold",
        "What do my documents say about buying gold on Diwali?",
        "what does my uploaded file say about my gold plan",
    ],
)
def test_private_questions_match_despite_filler_words(client, buyer_a, question):
    client.post(
        "/documents",
        headers=buyer_a,
        json={
            "title": "Notes",
            "text": "My maple gold plan: buy 2 grams on Diwali and keep 50 percent in FD.",
            "synthetic": True,
        },
    )
    answer = client.post("/chat", headers=buyer_a, json={"message": question}).json()
    assert "maple gold plan" in answer["reply"]
    assert answer["citations"] and answer["model_mode"] == "offline"


def test_topicless_private_question_returns_the_newest_document(client, buyer_a, buyer_b):
    for title, text in (
        ("Old", "First upload about maple."),
        ("New", "Second upload about cedar."),
    ):
        client.post(
            "/documents",
            headers=buyer_a,
            json={"title": title, "text": text, "synthetic": True},
        )
    client.post(
        "/documents",
        headers=buyer_b,
        json={"title": "Other", "text": "Someone else's secret.", "synthetic": True},
    )
    answer = client.post("/chat", headers=buyer_a, json={"message": "summarise my document"}).json()
    assert "cedar" in answer["reply"]
    assert "secret" not in answer["reply"]

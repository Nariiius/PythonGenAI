from app.agent.gemini import GeneratedText


class RecordingGenerator:
    def __init__(self):
        self.calls = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        return GeneratedText(
            "Gold prices can move both ways; GST and the buy/sell spread add cost. "
            "Digital gold is not SEBI-regulated, and this isn't personalized investment advice.",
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

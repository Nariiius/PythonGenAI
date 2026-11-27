from app.agent.gemini import GeneratedText


class FakeGenerator:
    def __init__(self, text):
        self.text = text
        self.calls = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        return GeneratedText(self.text, "gemini-test", 24, 18)


def test_ordinary_gold_chat_uses_model_wording_only(client, buyer_a, services):
    generator = FakeGenerator(
        "Gold prices can move both ways; GST and the buy/sell spread add cost. "
        "Digital gold is not SEBI-regulated, and this isn't personalized investment advice."
    )
    services.text_generator = generator
    message = "Is gold a good investment right now?"
    response = client.post("/chat", headers=buyer_a, json={"message": message})

    assert response.status_code == 200
    payload = response.json()
    assert payload["model_mode"] == "model_assisted"
    assert "buy/sell spread" in payload["reply"]
    assert len(generator.calls) == 1
    assert generator.calls[0]["message"] == message
    assert "buyer_a" not in generator.calls[0]
    assert "Authorization" not in generator.calls[0]


def test_comparison_and_numeric_quote_bypass_model(client, buyer_a, services):
    generator = FakeGenerator("model must not touch these replies")
    services.text_generator = generator

    comparison = client.post(
        "/chat", headers=buyer_a, json={"message": "Should I buy gold or put it in an FD?"}
    )
    quote = client.post(
        "/chat", headers=buyer_a, json={"message": "How much gold can I buy for 500 rupees?"}
    )

    assert comparison.json()["model_mode"] == "offline"
    assert "buy/sell spread" in comparison.json()["reply"]
    assert quote.json()["model_mode"] == "offline"
    assert quote.json()["quote"]["gold_value_inr"] == "485.44"
    assert generator.calls == []


def test_invalid_model_claim_uses_local_reply_and_does_not_log_raw_output(
    client, buyer_a, services
):
    generator = FakeGenerator("Gold returns are guaranteed and always go up.")
    services.text_generator = generator
    response = client.post("/chat", headers=buyer_a, json={"message": "Is gold a good investment?"})

    assert response.json()["model_mode"] == "offline_fallback"
    assert "not SEBI-regulated" in response.json()["reply"]
    log = services.settings.log_path.read_text(encoding="utf-8")
    assert "guaranteed and always" not in log


def test_provider_exception_falls_back_without_logging_exception_text(client, buyer_a, services):
    class BrokenGenerator:
        def generate(self, **kwargs):
            raise RuntimeError("PRIVATE-PROVIDER-ERROR")

    services.text_generator = BrokenGenerator()
    response = client.post("/chat", headers=buyer_a, json={"message": "Is gold a good investment?"})

    assert response.json()["model_mode"] == "offline_fallback"
    assert "PRIVATE-PROVIDER-ERROR" not in services.settings.log_path.read_text(encoding="utf-8")

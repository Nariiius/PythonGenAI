import json
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.agent.gemini import GeminiFlashTextGenerator, GeminiGenerationError
from app.config import Settings
from app.services import build_services


class FakeModels:
    def __init__(self, response):
        self.response = response
        self.call = None

    def generate_content(self, **kwargs):
        self.call = kwargs
        return self.response


def test_generator_rejects_empty_provider_output():
    models = FakeModels(SimpleNamespace(text="  ", model_version=None, usage_metadata=None))
    generator = GeminiFlashTextGenerator(
        api_key="secret",
        model="gemini-test",
        timeout_seconds=2,
        max_output_tokens=64,
        client=SimpleNamespace(models=models),
    )
    with pytest.raises(GeminiGenerationError):
        generator.rephrase(message="hi", approved_reply="Hello.", language="en")


def test_generator_reports_usage_and_the_model_that_answered():
    models = FakeModels(
        SimpleNamespace(
            text="Gold prices move both ways.",
            model_version="gemini-test-001",
            usage_metadata=SimpleNamespace(prompt_token_count=23, candidates_token_count=12),
        )
    )
    generator = GeminiFlashTextGenerator(
        api_key="secret",
        model="gemini-test",
        timeout_seconds=2,
        max_output_tokens=64,
        client=SimpleNamespace(models=models),
    )
    result = generator.answer(message="hi", language="en", facts=[], previous_reply=None)
    assert (result.model_version, result.input_tokens, result.output_tokens) == (
        "gemini-test-001",
        23,
        12,
    )
    assert models.call["config"]["max_output_tokens"] == 64


def test_gemini_api_key_is_secret_and_model_is_configurable():
    settings = Settings(
        gemini_api_key="never-print-this",
        gemini_model="gemini-test",
        gemini_rate_per_minute=3,
        gemini_global_per_minute=20,
    )
    assert isinstance(settings.gemini_api_key, SecretStr)
    assert "never-print-this" not in repr(settings)
    assert settings.gemini_model == "gemini-test"
    assert settings.gemini_rate_per_minute == 3
    assert settings.gemini_global_per_minute == 20


def test_service_factory_builds_generator_only_when_key_is_configured(settings, monkeypatch):
    from app.agent import gemini

    constructed = {}

    class FakeGenerator:
        def __init__(self, **kwargs):
            constructed.update(kwargs)

        def close(self):
            pass

    monkeypatch.setattr(gemini, "GeminiFlashTextGenerator", FakeGenerator)
    settings.gemini_api_key = SecretStr("api-secret")
    services = build_services(settings)
    try:
        assert isinstance(services.text_generator, FakeGenerator)
        assert constructed["api_key"] == "api-secret"
        assert constructed["model"] == settings.gemini_model
    finally:
        services.logger.close()


def test_generator_close_releases_client():
    class Client:
        models = FakeModels(None)
        closed = False

        def close(self):
            self.closed = True

    client = Client()
    generator = GeminiFlashTextGenerator(
        api_key="secret",
        model="gemini-test",
        timeout_seconds=2,
        max_output_tokens=64,
        client=client,
    )
    generator.close()
    assert client.closed is True


class SequencedModels:
    def __init__(self, outcomes):
        self.outcomes = dict(outcomes)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes[kwargs["model"]]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_generator(models, **overrides):
    options = {
        "api_key": "secret",
        "model": "primary",
        "timeout_seconds": 2,
        "max_output_tokens": 400,
        "fallback_models": ("backup", "last"),
        "client": SimpleNamespace(models=models),
    }
    return GeminiFlashTextGenerator(**(options | overrides))


def reply(text):
    return SimpleNamespace(text=text, model_version=None, usage_metadata=None)


def test_busy_primary_model_falls_through_to_the_next_one():
    models = SequencedModels(
        {"primary": RuntimeError("503 PRIVATE"), "backup": reply("Fine answer."), "last": None}
    )
    result = make_generator(models).answer(
        message="Is gold safe?", language="en", facts=["risk: x"], previous_reply=None
    )
    assert result.text == "Fine answer."
    assert result.model_version == "backup"
    assert [call["model"] for call in models.calls] == ["primary", "backup"]


def test_all_models_failing_raises_without_provider_text():
    models = SequencedModels(
        {name: RuntimeError("PRIVATE-BODY") for name in ("primary", "backup", "last")}
    )
    with pytest.raises(GeminiGenerationError) as error:
        make_generator(models).rephrase(message="hi", approved_reply="Hello there.", language="en")
    assert "PRIVATE-BODY" not in str(error.value)
    assert len(models.calls) == 3


def test_answer_sends_facts_language_and_context_without_tools_or_identity():
    models = SequencedModels({"primary": reply("ok")})
    make_generator(models).answer(
        message="why?", language="hinglish", facts=["gst: 3%"], previous_reply="Earlier reply."
    )
    call = models.calls[0]
    sent = json.loads(call["contents"])
    assert sent == {
        "FACTS": ["gst: 3%"],
        "PREVIOUS_ASSISTANT_REPLY": "Earlier reply.",
        "language": "hinglish",
        "user_message": "why?",
    }
    assert "tools" not in call["config"]
    assert call["config"]["thinking_config"] == {"thinking_level": "MINIMAL"}
    assert "secret" not in call["contents"]


def test_a_slow_failure_uses_up_the_budget_so_later_models_are_skipped():
    import time

    class SlowThenFail(SequencedModels):
        def generate_content(self, **kwargs):
            self.calls.append(kwargs)
            time.sleep(0.05)
            raise RuntimeError("timeout")

    models = SlowThenFail({})
    generator = make_generator(models, total_budget_seconds=0.01)
    with pytest.raises(GeminiGenerationError):
        generator.answer(message="hi", language="en", facts=[], previous_reply=None)
    assert [call["model"] for call in models.calls] == ["primary"]


def test_default_deadline_meets_the_apis_ten_second_minimum():
    settings = Settings()
    assert settings.gemini_timeout_seconds >= 10
    with pytest.raises(ValueError):
        Settings(gemini_timeout_seconds=4)


def test_a_slow_model_is_raced_by_the_next_one_after_the_hedge_delay():
    import time

    class Slow:
        def __init__(self):
            self.calls = []

        def generate_content(self, **kwargs):
            self.calls.append(kwargs["model"])
            if kwargs["model"] == "primary":
                time.sleep(0.5)
                return reply("Primary was slow.")
            return reply("Backup answered.")

    models = Slow()
    generator = make_generator(models, hedge_seconds=0.05, total_budget_seconds=5)
    started = time.monotonic()
    result = generator.answer(message="hi", language="en", facts=[], previous_reply=None)
    assert result.text == "Backup answered."
    assert time.monotonic() - started < 0.4
    assert models.calls == ["primary", "backup"]
    generator.close()


def test_a_fast_primary_never_starts_a_backup():
    models = SequencedModels({"primary": reply("Quick."), "backup": reply("No."), "last": None})
    result = make_generator(models, hedge_seconds=0.5).answer(
        message="hi", language="en", facts=[], previous_reply=None
    )
    assert result.text == "Quick." and [call["model"] for call in models.calls] == ["primary"]


def test_the_total_budget_caps_a_call_when_every_model_hangs():
    import time

    class Hang(SequencedModels):
        def generate_content(self, **kwargs):
            self.calls.append(kwargs["model"])
            time.sleep(0.6)
            return reply("too late")

    started = time.monotonic()
    with pytest.raises(GeminiGenerationError):
        make_generator(Hang({}), hedge_seconds=0.05, total_budget_seconds=0.2).answer(
            message="hi", language="en", facts=[], previous_reply=None
        )
    assert time.monotonic() - started < 0.5


def test_interpret_asks_for_json_labels_only_and_sends_just_the_message():
    models = SequencedModels({"primary": reply('{"intent": "buy", "frequency": null}')})
    result = make_generator(models).interpret(
        message="1500 ka gold chahiye", previous_reply="Gold moves both ways."
    )
    call = models.calls[0]
    assert json.loads(result.text)["intent"] == "buy"
    assert json.loads(call["contents"]) == {
        "PREVIOUS_ASSISTANT_REPLY": "Gold moves both ways.",
        "user_message": "1500 ka gold chahiye",
    }
    assert call["config"]["response_mime_type"] == "application/json"
    assert call["config"]["temperature"] == 0.0
    assert "Do not extract amounts" in call["config"]["system_instruction"]


def test_answer_prompt_and_facts_cover_ledger_sell_boundary_and_rate():
    from app.agent.facts import fact_texts
    from app.agent.gemini import ANSWER_INSTRUCTION

    facts_blob = "\n".join(fact_texts())
    assert "Ledger under Your Account" in facts_blob
    assert "not refreshed from a live market feed" in facts_blob
    assert "no sell or withdrawal flow" in ANSWER_INSTRUCTION
    assert "never say you cannot help with ledger" in ANSWER_INSTRUCTION
    assert "never invent example amounts" in ANSWER_INSTRUCTION


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_gemini_api_key_is_treated_as_unset(blank, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", blank)
    assert Settings().gemini_api_key is None
    assert Settings(gemini_api_key=blank).gemini_api_key is None

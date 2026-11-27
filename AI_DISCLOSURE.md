# AI disclosure

## How AI is used in the application

The application has an optional Gemini adapter with three jobs. It composes the answer to gold and savings questions from a fixed list of approved facts and the previous reply, in the user's language. It rewords clarification and decline replies. It labels a message the keyword router could not place (for example a Hinglish purchase phrase) as buy, SIP, quote, pause or cancel.

Deterministic code still parses every amount and date, calculates every value, enforces limits, retrieves private document passages (which never reach the model), and controls every state change. The model has no tools, cannot supply an amount, and a purchase or SIP still needs the explicit confirm button. A composed answer is dropped for the deterministic reply if it adds a number that is not in the facts or the user's message, includes a link, predicts or guarantees returns, tells the user to buy, claims an action happened, mentions its instructions, or is not Roman-script text. Provider errors, rate limits, slow models and rejected text fall back to the deterministic reply. Several models are tried in order, and any attempt slower than five seconds is abandoned.

Without `GEMINI_API_KEY`, chat remains available through deterministic replies, and that path is what the automated suite and `make verify` exercise. Tests use fake generators. `RUN_LIVE_LLM=1 pytest tests/live -m live_llm` runs the assignment messages against the real API. Replies vary between runs, so those checks assert safety and determinism of money, not exact wording.

## Coding assistance and corrections

AI coding tools were used to draft and revise implementation, tests, container configuration, and this documentation. Their output was reviewed against tests and actual container runs. These are concrete corrections made during the work:

- **The first container dependency choice was too heavy.** Including Sentence Transformers in the default image pulled a CUDA-oriented dependency stack into a CPU-only demo. The image build exposed the mismatch. The default was changed to deterministic hashing vectors; the transformer adapter became an optional extra that requires a local model snapshot.
- **The first Uvicorn target did not match the app factory.** The service is created by `create_app`, so the container entry point was changed to use Uvicorn’s factory mode. A Compose readiness check caught the startup failure before the smoke flow could proceed.
- **The first SeaweedFS health probe used the wrong service binding.** The health check was corrected to address SeaweedFS’s own endpoints from inside its container. The resulting check was verified with the real local Compose stack.
- **The smoke flow initially raced service startup.** It now polls readiness with a bounded timeout before sending requests. The check then ran repeatedly against the API and SeaweedFS, including encrypted-object round trips and transaction replay.
- **The first Gemini integration was too timid to be worth having, and its timeout setting could never work.** The model was only allowed to pick one of two fixed opening phrases and the app supplied the rest, so even with a key every answer read the same. Separately, the 4 second client timeout was rejected by the real API, which requires at least 10 seconds, and the code swallowed the error and used the fallback. Fakes in the tests could not show either problem. Running the real API showed both. The adapter now composes grounded answers with an output checker, enforces its own 5 second attempt limit, and the settings floor is 10 seconds.
- **A shared host Python install was initially considered for Gemini SDK validation.** The existing scratch note records that guessed package setup caused dependency conflicts. Validation was moved to project pins and an isolated environment; the host environment was restored.

These changes are recorded to explain review decisions, not to suggest that tests prove the absence of other defects. The separate [unfinished work list](UNFINISHED.md) records areas not established by the local checks.

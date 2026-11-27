# AI disclosure

## How AI is used in the application

The application has an optional Gemini Flash adapter for ordinary gold Q&A and clarification wording. Deterministic code chooses the intent and approved facts, calculates all values, handles comparisons, retrieves private document passages, and controls every state change. The model receives an approved reply to rephrase, has no tools, and is bypassed for comparisons, document questions, quotes, and actions. Output checks reject added numbers, prices, dates, links, or unsupported investment claims. Provider errors, rate limits, and rejected text fall back to the deterministic reply.

Without `GEMINI_API_KEY`, chat remains available through deterministic replies. Automated tests use fake generators and do not make live Gemini calls. Compose smoke verification exercises the keyless path. A live provider’s latency, availability, and language quality have not been evaluated as part of this verification.

## Coding assistance and corrections

AI coding tools were used to draft and revise implementation, tests, container configuration, and this documentation. Their output was reviewed against tests and actual container runs. These are concrete corrections made during the work:

- **The first container dependency choice was too heavy.** Including Sentence Transformers in the default image pulled a CUDA-oriented dependency stack into a CPU-only demo. The image build exposed the mismatch. The default was changed to deterministic hashing vectors; the transformer adapter became an optional extra that requires a local model snapshot.
- **The first Uvicorn target did not match the app factory.** The service is created by `create_app`, so the container entry point was changed to use Uvicorn’s factory mode. A Compose readiness check caught the startup failure before the smoke flow could proceed.
- **The first SeaweedFS health probe used the wrong service binding.** The health check was corrected to address SeaweedFS’s own endpoints from inside its container. The resulting check was verified with the real local Compose stack.
- **The smoke flow initially raced service startup.** It now polls readiness with a bounded timeout before sending requests. The check then ran repeatedly against the API and SeaweedFS, including encrypted-object round trips and transaction replay.
- **A shared host Python install was initially considered for Gemini SDK validation.** The existing scratch note records that guessed package setup caused dependency conflicts. Validation was moved to project pins and an isolated environment; the host environment was restored.

These changes are recorded to explain review decisions, not to suggest that tests prove the absence of other defects. The separate [unfinished work list](UNFINISHED.md) records areas not established by the local checks.

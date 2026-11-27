# Simplify Money digital-gold demo

A local FastAPI demo for gold questions, exact purchase quotes, confirmed purchases, recurring SIPs, private synthetic documents, and user-owned support and history. Transactions and prices are simulated; this project does not move money or contact a live gold-price feed.

## Run it

Requirements: Docker Desktop with Compose v2. The default stack needs no hosted API credentials.

```sh
docker compose up -d --build
```

Open <http://127.0.0.1:8000>. Compose binds the API to loopback. SeaweedFS and its S3 endpoint stay on the private Compose network. The app creates a private bucket on startup and writes SQLite data, generated credentials, and JSONL logs to named volumes.

Run the end-to-end smoke flow and the full suite:

```sh
make verify
make test
make lint
make web-test
```

`make verify` can be repeated. It checks readiness, a keyless chat response, encrypted upload/download/delete against SeaweedFS, a purchase and replay, three daily SIP instalments, a fail-closed stale-price outage, and a logs-only user trace. Each run uses synthetic data in a separate Compose project with its own volumes and removes the project after verification.

`make web-test` runs the dashboard script tests with a local Node.js install. The same tests also run inside `pytest` when `node` is on the path, and are reported as skipped in the Docker `checks` image, which has no Node.js.

Useful operations:

```sh
make trace USER=11111111-1111-4111-8111-111111111111
make run-due ARGS="--as-of 2026-11-29"
make gc
make backup
make down
make reset-demo
```

`make reset-demo` removes the Compose volumes, including the local database, tokens, logs, backups, and object store. Keep anything you need before running it. To inspect a demo token locally, read its file inside the app container, for example `docker compose exec -T app cat /app/data/secrets/buyer_a.token`. Tokens are generated once, kept in mode `0600` files, and stored as hashes in SQLite.

**Try it without a token.** Compose starts with `OPEN_DEMO_ACCESS=true`, so a request can name a demo buyer in a header. This works for `buyer_a` and `buyer_b` only; the operator always needs its token, and a bearer token still works and takes priority:

```sh
curl -s -H 'X-Demo-User: buyer_a' -H 'Content-Type: application/json' \
  -d '{"message":"Buy gold worth 500 rupees"}' http://127.0.0.1:8000/chat
```

The dashboard accepts `buyer_a` in its token box. This is a demo convenience, not authentication: anyone who can reach the port can act as either buyer. Set `OPEN_DEMO_ACCESS=false` to require tokens. The startup log line records the mode as `access_mode`.

To have Gemini write the replies, copy `.env.example` to `.env`, set `GEMINI_API_KEY`, then restart the app (`make down && make up`). The key is optional and is never logged. With it, Gemini answers gold and savings questions from a fixed fact list and the previous reply, rewords clarification and decline messages, and labels requests the keyword router could not place, such as a Hinglish purchase phrase. Code still parses amounts and dates, does all money math, enforces limits, keeps private documents away from the model, and requires the confirm button for every purchase and SIP. Replies the model writes are checked and replaced by the offline reply if they add figures, links, predictions or advice to buy. Without a key the offline replies are used, and `make verify` and the test suite run that way. The dashboard shows which mode produced each reply.

The configured rate defaults to `₹7,768.00/gram` and is explicitly a demo value, not a live quote. Purchase totals include 3% GST. Prices use a five-minute cache; new transactions fail closed if the provider is unavailable and that cache is expired. See [decisions](DECISION_LOG.md) for the policy and [unfinished work](UNFINISHED.md) for model and deployment limits.

## What is implemented

- Decimal-only purchase calculations, two-decimal INR and four-decimal grams, explicit preview and confirmation, idempotent replay, and a caller-owned ledger.
- Daily, weekly, and monthly SIP schedules with day-of-month clamping, versioned pause/resume/cancel, and unique dated instalments.
- SQLite migrations, bearer identity and role checks, redacted JSONL, append-only audit events, replay-safe operations, and a logs-only trace tool.
- AES-GCM encrypted synthetic text uploads in SeaweedFS, owner-scoped retrieval, deletion/retention, memory/history controls, feedback and support workflows.
- A configurable Gemini text adapter with model fallback and output checks. The default Compose image uses deterministic 384-dimensional hashing vectors; the optional `embeddings` extra enables a local Sentence Transformers adapter when a model snapshot is supplied.
- Verified backup and isolated restore commands: `python -m scripts.demo backup --output /app/backups/archive.zip` and `python -m scripts.demo restore --input <archive> --target-data <fresh-directory> --secrets-dir <key-directory>`.

## API map

The interactive dashboard is at `/`. Core endpoints include:

| Purpose | Endpoints |
|---|---|
| Status and caller | `GET /healthz`, `GET /readyz`, `GET /me` |
| Chat and history | `POST /chat`, `/conversations`, `/conversations/{id}/turns`, and `GET/DELETE /privacy/...` |
| Purchases | `POST /purchases/preview`, `POST /purchases`, `GET /users/{user_id}/ledger` |
| SIPs | `POST /sips/preview`, `POST /sips`, `GET /sips`, `POST /sips/{sip_id}/pause`, `/resume`, `/cancel` |
| Private documents | `POST /documents`, `GET /documents`, `GET` and `DELETE /documents/{document_id}` |
| Support and operations | `/support/tickets`, `/feedback`, `/operator/tickets`, `/operator/feedback`, `/operator/write-pause` |

Requests that change state accept `Idempotency-Key`; successful replays return the saved result. Demo buyer and operator tokens are separate. Buyer records are owner-filtered, and operator-only routes require the operator role.

## Verification

The local suite currently passes **186 tests**. In addition, the Compose smoke flow has passed against the running SeaweedFS and API containers, including an encrypted object round trip and a replay-safe simulated purchase. Lint is `ruff check .`.

The application and transitive runtime/test dependencies are pinned in `requirements.lock`; the optional model package is in `pyproject.toml`. Default chat and tests use no Gemini key. Read [decision log](DECISION_LOG.md), [AI disclosure](AI_DISCLOSURE.md), [governance mapping](GOVERNANCE.md), and [unfinished items](UNFINISHED.md) before treating this demo as production software.

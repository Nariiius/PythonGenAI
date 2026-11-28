# Architecture

This document explains how the Simplify Money digital-gold demo is built, what it can do, and where each rule is enforced. Every diagram is Mermaid text in this file. Rendered SVG copies are in [`diagrams/`](diagrams/) for viewers that do not render Mermaid.

| # | Diagram | SVG |
|---|---|---|
| 1 | System context and deployment | [svg](diagrams/01-system-context.svg) |
| 2 | Layers | [svg](diagrams/02-layers.svg) |
| 3 | Chat turn | [svg](diagrams/03-chat-turn.svg) |
| 4 | Purchase confirmation | [svg](diagrams/04-purchase-confirm.svg) |
| 5 | SIP lifecycle | [svg](diagrams/05-sip-lifecycle.svg) |
| 6 | SIP execution | [svg](diagrams/06-sip-execution.svg) |
| 7 | Price and outage policy | [svg](diagrams/07-price-outage-policy.svg) |
| 8 | Idempotency | [svg](diagrams/08-idempotency.svg) |
| 9 | Data model | [svg](diagrams/09-data-model.svg) |
| 10 | Documents and retrieval | [svg](diagrams/10-documents-retrieval.svg) |
| 11 | Observability | [svg](diagrams/11-observability.svg) |

The short version: **the model may choose words, never numbers or actions.** Python parses amounts, does all money math in `Decimal`, enforces limits, and writes the ledger. Every purchase or SIP needs an explicit confirm step, and database constraints make a double charge impossible.

## 1. What it can do

| Capability | What happens | Main code |
|---|---|---|
| Gold conversation | Routes English and Hinglish messages to an intent, answers from a fixed fact list, refuses injection and off-topic requests | `app/agent/` |
| Exact quotes | 3% GST gross-up: ₹500.00 becomes ₹485.44 gold + ₹14.56 GST, grams to 4 dp | `app/domain/money.py` |
| One-time purchase | Preview, then explicit confirm, then one ledger row. Replays return the original result | `app/domain/purchases.py` |
| SIPs | Daily, weekly, monthly. Pause, resume, cancel. One instalment per SIP and date | `app/domain/sips.py`, `sip_schedule.py` |
| Price outage handling | Cached price inside a 5-minute lock, otherwise transactions fail with HTTP 503 | `app/domain/pricing.py` |
| Private documents | AES-GCM encrypted upload to S3, owner-scoped search used in chat answers | `app/infra/documents.py`, `app/agent/retrieval.py` |
| History, memory, privacy | Conversations, preferences, export and erase | `app/infra/history.py`, `memory.py`, `app/api/privacy.py` |
| Support and feedback | Tickets, operator queue, feedback | `app/infra/support*.py` |
| Operations | Write-pause switch, audit outbox, GC, backup and restore, logs-only trace | `app/infra/`, `scripts/` |

## 2. System context and deployment

One FastAPI process serves the dashboard and the API. It uses SQLite for all state and SeaweedFS for encrypted document objects. Gemini is optional. Without a key, the offline replies are used and no network call is made.

```mermaid
flowchart LR
    subgraph Clients
        WEB["Browser dashboard<br/>app/web"]
        CLI["curl / scripts.demo CLI"]
    end

    subgraph Compose["Docker Compose"]
        subgraph APP["app container :8000 (loopback only)"]
            API["FastAPI<br/>api / agent / domain / infra"]
            SCHED["audit export loop<br/>(background task)"]
        end
        SEAWEED[("SeaweedFS S3<br/>encrypted documents")]
        CHECKS["checks container<br/>pytest and ruff, no network"]
    end

    subgraph Volumes
        DATA[("app-data<br/>SQLite WAL, tokens, keys")]
        LOGS[("app-logs<br/>app.jsonl")]
        BACKUPS[("app-backups")]
    end

    GEMINI["Gemini Flash<br/>(optional, needs GEMINI_API_KEY)"]
    PRICE["PriceProvider<br/>configured demo rate"]

    WEB -->|HTTP JSON| API
    CLI -->|HTTP or in-process| API
    API --> DATA
    API --> LOGS
    API -->|S3 API, private network| SEAWEED
    API -.->|text only, validated| GEMINI
    API --> PRICE
    SCHED --> LOGS
    API --> BACKUPS
```

## 3. Layers and dependency direction

Routes call services. Services call pure domain logic and infrastructure. Nothing in `domain/` imports from `api/` or `agent/`. `AppServices` (built once in `app/services.py`) is the container tests use to swap in fake clocks, price providers, embedders and object stores.

```mermaid
flowchart TB
    API["<b>app/api</b>: HTTP boundary<br/>routers: chat, gold, sips, documents, support, privacy, memory, operations, system<br/>middleware (request_id, body limit, timing), auth deps, error handlers"]
    AGENT["<b>app/agent</b>: conversation<br/>guardrails, router + slots, context, interpret (optional model label)<br/>replies + facts (offline), gemini, answer_guard, retrieval"]
    DOMAIN["<b>app/domain</b>: deterministic rules<br/>money (Decimal), pricing (cache + lock), purchases, sips + sip_schedule<br/>idempotency, guards (write-pause), types"]
    INFRA["<b>app/infra</b>: storage and integrations<br/>db + migrations, prices (PriceProvider), auth, logging + audit<br/>documents + crypto + objects, history, memory, support, budgets, backup, restore"]

    API -->|"chat"| AGENT
    API -->|"purchases, SIPs"| DOMAIN
    AGENT -->|"proposals, quotes"| DOMAIN
    AGENT --> INFRA
    DOMAIN --> INFRA
    API --> INFRA
```

## 4. A chat turn

`POST /chat` never moves money. It produces a reply and, when the user asked to buy or start a SIP, a **proposal** with a confirm action. The model sees only a fixed fact list and the previous reply, never private documents.

```mermaid
flowchart TD
    A["POST /chat"] --> B["Auth: bearer token or X-Demo-User<br/>request_id, body limit"]
    B --> C{"Same request seen before?<br/>(idempotency key or fingerprint)"}
    C -->|yes| C1["Return stored reply<br/>idempotent_replay: true"]
    C -->|no| D{"Rate budget left?"}
    D -->|no| D1["429 rate_limited"]
    D -->|yes| E["Find or create conversation<br/>(owner scoped)"]
    E --> F["guardrails.check_prompt<br/>route_message: intent, language, amount, frequency"]
    F --> G{"Injection or<br/>prompt extraction?"}
    G -->|yes| G1["Polite refusal<br/>log security_event"]
    G -->|no| H["context.py: amendments, follow-ups,<br/>offer choices"]
    H --> I{"Router placed<br/>the intent?"}
    I -->|no| I1["interpret.py: Gemini picks a label only<br/>(skipped without a key)"]
    I -->|yes| J
    I1 --> J["replies.py: draft offline reply"]
    G1 --> Z
    J --> K{"Document question?"}
    K -->|yes| K1["retrieval.py over the caller's<br/>own chunks"]
    K -->|no| K2["attach public source citations"]
    K1 --> L
    K2 --> L["gemini.py rewrites the text<br/>(optional)"]
    L --> M{"answer_guard passes?<br/>no new numbers, links, predictions,<br/>buy advice, prompt leaks"}
    M -->|no| M1["keep the offline reply"]
    M -->|yes| M2["use model wording"]
    M1 --> N
    M2 --> N{"Buy or SIP intent<br/>with an amount?"}
    N -->|yes| N1["money.py + pricing.py build terms<br/>domain stores a proposal with expiry"]
    N -->|no| O
    N1 --> O["write_tx: save turn, proposal,<br/>idempotency record, audit event"]
    O --> Z["Response: reply, disclosures,<br/>proposal and confirm action if any"]
```

## 5. One-time purchase: preview, confirm, ledger

The confirm call is separate from chat and carries the proposal ID. The price is re-checked against the lock window at confirm time.

```mermaid
sequenceDiagram
    autonumber
    actor U as Buyer
    participant API as POST /purchases
    participant PR as pricing.py
    participant DB as SQLite (write_tx)
    participant L as Logger + audit

    U->>API: confirm proposal_id (+ Idempotency-Key)
    API->>DB: find stored replay for this key
    alt replay found
        DB-->>API: original receipt
        API-->>U: same ledger_tx_id, idempotent_replay true
    else first time
        API->>PR: fetch_price(info) probe
        API->>DB: BEGIN IMMEDIATE, load proposal owned by caller
        Note over API,DB: reject if kind wrong, revoked, expired, or write-pause is on
        API->>PR: check_locked_price(terms, now)
        alt lock valid (under 5 minutes)
            API->>DB: INSERT ledger row, mark proposal confirmed, save idempotency record
            API->>L: approval_received, purchase_committed, audit row
            API-->>U: 200 receipt (gold, GST, grams, price_source)
        else expired and provider up
            API-->>U: 409 quote_expired, preview again
        else expired and provider down
            API-->>U: 503 price_unavailable (fail closed)
        end
    end
```

## 6. SIP lifecycle

A SIP is created from a proposal after confirmation. Each state change carries a version number, so a stale client gets 409 instead of overwriting a newer change. Cancelled is terminal.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> active: confirm proposal
    active --> paused: pause
    paused --> active: resume (next date after today)
    active --> cancelled: cancel
    paused --> cancelled: cancel
    cancelled --> [*]: terminal, later changes return 409
```

## 7. SIP execution and schedules

`scripts.demo run-due` (or `run_due` in code) finds active SIPs with a due date and calls `execute_slot` for each. The ledger's `UNIQUE (sip_id, scheduled_date)` makes a second run a no-op that returns the existing receipt.

```mermaid
flowchart TD
    A["run-due --as-of DATE (default limit 50)"] --> B["pick the earliest active SIP<br/>with next_run_date <= DATE"]
    B --> C["execute_slot(sip_id, scheduled_date)"]
    C --> D{"ledger row already exists<br/>for sip_id + scheduled_date?"}
    D -->|yes| D1["replayed: return the existing receipt"]
    D -->|no| E{"SIP active and<br/>next_run_date = this date?"}
    E -->|no| E1["skipped (slot_not_due)"]
    E -->|yes| F["fetch_price(transaction)"]
    F --> G{"Price usable?<br/>live, or cache under 5 min"}
    G -->|no| G1["blocked: log sip_instalment_blocked<br/>no ledger row, run stops, next run retries"]
    G -->|yes| H["money.py: gross-up and grams"]
    H --> I["write_tx: check write-pause,<br/>INSERT ledger row kind sip_instalment<br/>(UNIQUE sip_id + date), advance next_run_date"]
    I --> J["committed: log ledger_tx_id"]
    D1 --> B
    E1 --> B
    J --> B
```

Monthly schedules store `anchor_day` and clamp per month with `min(anchor_day, last_day)`, so the anchor survives short months:

| Anchor | Jan | Feb (non-leap) | Feb (leap) | Mar | Apr |
|---|---|---|---|---|---|
| 31 | 31 | 28 | 29 | 31 | 30 |

## 8. Price source and outage policy

Info answers may show an old price with its age. Transactions never run on a price older than the 5-minute lock. `SIMULATE_PRICE_OUTAGE=true` (or the settings flag) forces the provider to fail for testing.

```mermaid
flowchart TD
    A["fetch_price(purpose)"] --> B{"Provider available?<br/>(no outage flag)"}
    B -->|yes| C["get_buy_rate(timeout 2.5s)"]
    C -->|ok| C1["save to price_cache<br/>source = configured"]
    C -->|error| D
    B -->|no| D["read last-known-good from price_cache"]
    D --> E{"Cache exists?"}
    E -->|no| N["no price"]
    E -->|yes| F{"Age under 5 min?"}
    F -->|yes| F1["source = cache_within_lock"]
    F -->|no| G{"purpose = info?"}
    G -->|yes| G1["source = cache_stale<br/>reply discloses the age"]
    G -->|no| N
    N --> H{"purpose?"}
    H -->|info| H1["answer without a price<br/>no invented number"]
    H -->|transaction| H2["HTTP 503 price_unavailable<br/>fail closed, no ledger write"]
```

## 9. Idempotency: why nothing charges twice

Three layers, each backed by the database and not by memory.

```mermaid
flowchart TB
    REQ["Request with Idempotency-Key<br/>or none"] --> FP["Build intent:<br/>HMAC(key) and HMAC(payload)"]
    FP --> L1{"idempotency_records<br/>PK owner + operation + key_digest"}
    L1 -->|same key, same payload| R1["Return saved response<br/>idempotent_replay: true"]
    L1 -->|same key, different payload| R2["409 conflict"]
    L1 -->|new| TX["write_tx (BEGIN IMMEDIATE)"]
    TX --> L2["ledger.proposal_id UNIQUE<br/>purchase confirmed once per proposal"]
    TX --> L3["ledger UNIQUE sip_id + scheduled_date<br/>one instalment per SIP date"]
    L2 --> OK["commit ledger row<br/>and idempotency record together"]
    L3 --> OK
```

Chat requests without a header get a deterministic fingerprint scoped to the conversation offer, so a retried identical message reuses its quote.

## 10. Data model

All amounts are decimal strings in `STRICT` tables, never floats. Six numbered migrations in `app/infra/migrations/` build the schema.

```mermaid
erDiagram
    users ||--o{ proposals : owns
    users ||--o{ sips : owns
    users ||--o{ ledger : owns
    users ||--o{ conversations : owns
    users ||--o{ documents : owns
    users ||--o{ support_tickets : opens
    users ||--o{ idempotency_records : scopes
    proposals ||--o| ledger : "purchase (UNIQUE proposal_id)"
    proposals ||--o| sips : "creates (UNIQUE proposal_id)"
    sips ||--o{ ledger : "instalments (UNIQUE sip_id, scheduled_date)"
    conversations ||--o{ turns : contains
    documents ||--o{ chunks : "split into"
    documents ||--o| document_jobs : "indexing state"
    chunks ||--|| chunks_fts : "FTS5 index"
    turns }o--o{ documents : "turn_documents"

    ledger {
        text ledger_tx_id PK
        text kind "purchase or sip_instalment"
        text total_inr
        text gold_value_inr
        text gst_inr
        text buy_price_per_gram
        text grams
        text price_source
        text scheduled_date
    }
    sips {
        text sip_id PK
        text frequency "daily weekly monthly"
        int anchor_day
        text next_run_date
        text status "active paused cancelled"
        int version
    }
    proposals {
        text proposal_id PK
        text kind "purchase or sip"
        text terms_json
        text expires_at
        text confirmed_at
        text revoked_at
    }
    price_cache {
        int slot PK "single row"
        text price_inr_per_gram
        text observed_at
    }
```

Other tables: `audit_events` and `audit_outbox` (append-only audit and retryable export), `preferences`, `privacy_versions`, `budgets` (rate limits), `public_sources`, `feedback`, `settings` (write-pause flag), `schema_versions`.

## 11. Private documents and retrieval

Documents are encrypted in the app before they leave it, so SeaweedFS only ever stores ciphertext. Chat searches only the caller's chunks plus public sources. Private text never goes to the model.

```mermaid
flowchart TB
    U["POST /documents<br/>synthetic text"] --> V["validate size and type"]
    V --> E["AES-GCM encrypt<br/>(document_crypto.py)"]
    E --> S[("SeaweedFS S3 object")]
    E --> J["documents + document_jobs row"]
    J --> CH["split into chunks"]
    CH --> FTS[("chunks_fts<br/>FTS5 lexical")]
    CH --> EMB[("384-dim embeddings<br/>hashing or Sentence Transformers")]

    Q["Chat question about a document"] --> RET["retrieval.py<br/>owner filter, then lexical + semantic rank fusion"]
    FTS --> RET
    EMB --> RET
    RET --> ANS["deterministic answer with citations<br/>(no model sees private text)"]

    DEL["DELETE /documents or retention sweep"] --> S
    DEL --> J
```

## 12. Observability and trust boundaries

Every request gets a `request_id`. Log events pass through an allowlist, so an utterance, token or prompt cannot be logged by accident. Audit rows commit in the same transaction as the business result, then export to the same JSONL file through a retryable outbox.

```mermaid
flowchart TB
    REQ["Request"] --> MW["middleware assigns request_id"]
    MW --> ROUTE["route, agent, domain"]
    ROUTE -->|"emit(event_type, fields)"| LG["logging.py<br/>allowlist + redaction"]
    ROUTE -->|same transaction as ledger write| AU[("audit_events + audit_outbox")]
    AU --> DR["drain_outbox loop (0.25s)"]
    DR --> LG
    LG --> OUT1["stdout JSON line"]
    LG --> OUT2[("logs/app.jsonl")]
    OUT2 --> TR["scripts.trace_user USER_ID<br/>chronological timeline from logs alone"]
```

Access control:

| Caller | How identified | Can do |
|---|---|---|
| Buyer | Bearer token, or `X-Demo-User: buyer_a` when `OPEN_DEMO_ACCESS=true` | Own chat, purchases, SIPs, documents, tickets |
| Operator | Bearer token only | Write-pause, ticket and feedback queues |
| Anonymous | none | `/healthz`, `/readyz`, the dashboard page and static files |

Tokens are generated once into `0600` files and stored as SHA-256 hashes. Buyer data is filtered by owner on every read.

## 13. Repository map

```text
codebase/
├── app/
│   ├── main.py            create_app(): middleware, error handlers, routers, audit worker
│   ├── services.py        AppServices container, build_services()
│   ├── config.py          typed Settings (Decimal money, limits, TTLs, flags)
│   ├── api/               routers, schemas, middleware, deps, error mapping
│   ├── agent/             router, guardrails, context, replies, gemini, answer_guard, retrieval
│   ├── domain/            money, pricing, purchases, sips, sip_schedule, idempotency, types
│   ├── infra/             db + migrations, prices, auth, logging, audit, documents, crypto, objects,
│   │                      history, memory, support, budgets, backup, restore, maintenance
│   ├── web/               single-page dashboard (index.html, app.js, style.css)
│   └── data/sources/      versioned public source snippets
├── scripts/               demo (run-due, gc, backup, restore), trace_user, verify_flow, init_bucket
├── tests/                 unit, integration, web
├── ops/                   SeaweedFS config, verify compose file
├── docs/                  this file and diagrams/
├── DECISION_LOG.md  AI_DISCLOSURE.md  UNFINISHED.md  GOVERNANCE.md
└── Dockerfile  docker-compose.yml  Makefile
```

## 14. How to verify the claims here

| Claim | Command |
|---|---|
| Whole stack works end to end | `make verify` |
| All 16 messages and 6 sequences | `make eval` |
| Full suite and lint | `make test`, `make lint` |
| A user's story from logs only | `make trace USER=<user-id>` |
| Outage behaviour | set `SIMULATE_PRICE_OUTAGE=true`, then try a purchase (expect 503) |

## 15. Regenerating the SVGs

The SVGs in `diagrams/` are rendered from the Mermaid blocks above with `@mermaid-js/mermaid-cli`. Edit the Mermaid text here first, then re-render. A Chromium-based browser (Brave works, via `executablePath` in a puppeteer config) is needed for rendering and is not part of the Docker image.

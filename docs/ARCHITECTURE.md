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


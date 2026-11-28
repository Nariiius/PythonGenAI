# Unfinished Work & Next Steps

The demo passed Ruff, `make verify`, and 632 tests in Compose. The local suite passed 633 tests with Node.js available. These are the remaining implementation gaps and how I would approach them.

1. **Live Gold Price Feed & Real SafeGold / UPI Settlement**
   - *Current state:* Uses a configured demo rate (`₹7,768.00/g`) behind `PriceProvider` with a 5-minute SQLite cache and `SIMULATE_PRICE_OUTAGE` fault injection. Purchases and SIP instalments write simulated ledger entries; sell/redeem is not implemented.
   - *How I'd approach it:* Add a vendor adapter behind the existing `PriceProvider` protocol with a short timeout and circuit breaker. Settle purchases through authenticated, idempotent webhooks and reconcile the ledger against provider receipts before supporting sales or refunds.

2. **Bundled Semantic Retrieval Model (vs. Default Hashing Vectors)**
   - *Current state:* Default Compose uses deterministic 384-d hashing vectors so `docker compose up` stays fast and CPU-only; Sentence Transformers is wired as an optional extra needing a local snapshot.
   - *How I'd approach it:* Bake a quantized CPU ONNX export of `paraphrase-multilingual-MiniLM-L12-v2` into a multi-stage Docker build (or dedicated embedding sidecar) and benchmark Hinglish recall against `tests/` fixtures.

3. **Offline Chat Breadth & Systematic Live LLM Eval Harness**
   - *Current state:* Keyless fallback (`make test` / `make verify`) uses rule-based routing with fixed Q&A topics; live Gemini quality was verified interactively and via opt-in `RUN_LIVE_LLM=1` tests rather than a large scored dataset.
   - *How I'd approach it:* Build a 50+ turn English/Hinglish golden eval dataset with automated checks for `answer_guard` false-rejection rates and human rubric scoring across model upgrades.

4. **Production Authentication & Key Lifecycle**
   - *Current state:* Compose sets `OPEN_DEMO_ACCESS=true` so reviewers can use `X-Demo-User: buyer_a` on loopback without managing tokens (operator routes still require bearer tokens). Document encryption keys live in `data/secrets/`.
   - *How I'd approach it:* Replace open demo headers with short-lived JWT/OIDC verification, move document-encryption keys to AWS KMS/HashiCorp Vault with key-version rotation, and add per-IP/per-account rate limiting at an API gateway.

5. **Multi-Node Scaling & Scheduled Background Workers**
   - *Current state:* Single-node SQLite (WAL) + single SeaweedFS instance; due SIP instalments execute via `scripts.demo run-due` CLI.
   - *How I'd approach it:* Migrate storage adapters to Postgres + managed S3 for horizontal scaling, and run `run-due` + `gc` on an idempotent cron/worker with distributed advisory locks.

6. **Independent security and compliance review**
   - *Current state:* `GOVERNANCE.md` maps demo controls to published frameworks. Production deployment, independent assurance, monitoring and recovery drills are outside the demo.
   - *How I'd approach it:* Review data flows and access boundaries against an explicit threat model, test recovery from a backup and capture the evidence needed for an independent review.

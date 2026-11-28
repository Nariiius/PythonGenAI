# Decision Log

Trade-offs from building the Task 2 backend.

1. **Let Gemini Flash run the conversation, while keeping money, comparisons, and actions deterministic.**
   - *Decided:* Use Gemini Flash to compose natural English/Hinglish answers from an approved fact list, reword clarifications/declines, and label ambiguous intents when the keyword router is unsure — while Python executes all math, comparisons, limit checks, and state transitions.
   - *Rejected:* Keeping Gemini restricted to picking between two canned opening phrases (`opener-only` mode) so Python templates printed everything.
   - *Why (and what felt unsure):* I initially worried letting an LLM write full replies would hallucinate prices or tax rules. When I tested the early build live, though, it felt like a rigid `if/else` script — not a Gen AI app. Pushing Gemini to own the prose while gating its output through `answer_guard.py` gave natural multi-turn follow-ups without risking financial accuracy.

2. **Treat user-entered rupee amounts as GST-inclusive (`Decimal` 3% gross-up).**
   - *Decided:* `gold_value = round(total / 1.03, 2)` and `gst = total - gold_value` using `decimal.Decimal` (`ROUND_HALF_UP`), with 4-dp grams.
   - *Rejected:* Adding 3% on top of the requested amount (so a ₹500 request charges ₹515), or using Python `float`.
   - *Why:* Matches Simplify Money's own worked example (`₹500.00 → ₹485.44 + ₹14.56`), guarantees `gold_value + gst == total_inr` cleanly, and ensures a buyer entering the ₹10.00 minimum pays exactly ₹10.00.

3. **Require an explicit confirmation button after chat quotes (`POST /purchases`, `POST /sips`).**
   - *Decided:* Chat creates a time-bounded proposal with terms stored on the server. **Review and confirm** records a purchase. **Review SIP schedule** activates a plan, and each due instalment writes its own ledger row. API callers use the same confirmation endpoints as the dashboard.
   - *Rejected:* Auto-executing purchases from chat phrases or treating `"yes"` / `"ok"` text as transaction confirmation.
   - *Why:* A user saying *"1000 ka gold le lo"* or *"ok"* in chat might still be checking the breakup or replying to an earlier topic — and prompt injections try to hijack chat confirmation. Requiring an explicit confirmation step also lets conversational `"yes"`/`"ok"` flow naturally to Gemini when no action is pending.

4. **Atomically withdraw superseded or dismissed proposals inside the DB transaction.**
   - *Decided:* Added a terminal `withdrawn` proposal state (`cb25478`); revising an amount (*"Make it 800"*) or saying *"Cancel that"* marks the earlier proposal withdrawn in the same transaction (`c01dd63`) and disables stale UI buttons.
   - *Rejected:* Relying only on frontend button disabling or leaving older proposals valid until their 5-minute TTL expired.
   - *Why:* During audit testing, I asked for ₹500, revised to ₹800, and confirmed both — creating two purchases. Server-side atomic withdrawal prevents double-spending under concurrent clicks or replays.

5. **Enforce idempotency in SQLite constraints and keep keyed SIP retries replayable after expiry.**
   - *Decided:* Uniquely identify requests by caller, operation and HMAC key digest, and store a request digest to detect reuse with different payloads. Enforce `UNIQUE(sip_id, scheduled_date)` on instalments and keep keyed SIP previews replayable after the 15-minute approval window (`080a2bc`).
   - *Rejected:* In-memory idempotency caches or deleting preview replay mappings on expiry.
   - *Why:* An in-memory dict breaks across restarts/workers, and expiring keyed SIP previews caused a late retry to create a second active SIP during our failure tests.

6. **Mirror Simplify Money's 5-minute price lock and fail closed (`503`) on expired outages.**
   - *Decided:* Cache the last usable price snapshot in SQLite for 300s (`SIMULATE_PRICE_OUTAGE` toggles failure). During an outage: Q&A discloses staleness or answers qualitatively; writes succeed only inside the 5-minute lock (`cache_within_lock`) and fail closed with `503` once expired, leaving due SIP slots pending.
   - *Rejected:* Failing immediately on any provider blip (too brittle) or silently charging on hours-old cached prices (financially unsafe).
   - *Why:* Aligns with Simplify Money's real 5-minute checkout price lock and keeps the user's ledger honest when upstream feeds drop.

7. **Clamp Day-31 monthly SIPs per month and refuse silent backfilling on past start dates.**
   - *Decided:* Store `anchor_day = 31` and resolve `min(anchor_day, last_day_of_month)` in `Asia/Kolkata` each month. For *"starting yesterday"*, propose the next eligible future date for user confirmation.
   - *Rejected:* Naive `+1 month` date arithmetic (which permanently shifts Jan 31 → Feb 28 → Mar 28) or auto-charging missed past dates immediately.
   - *Why:* A user asking for *"every month from the 31st"* expects Mar 31 after Feb 28, and silently charging a backdated instalment on setup would surprise the buyer.

8. **Use SQLite (`TEXT` decimals, WAL, FTS5, append-only audit triggers) over Postgres + Redis.**
   - *Decided:* Single-file SQLite database storing exact money/gram values as fixed-scale `TEXT`, paired with FTS5 and SQLite triggers that block `UPDATE`/`DELETE`/`REPLACE` on audit rows.
   - *Rejected:* Running separate Postgres, pgvector, and Redis containers.
   - *Why (and what felt unsure):* Postgres is stronger for multi-node concurrency, so I briefly considered it, but for a local assignment evaluated via `docker compose up`, SQLite eliminates multi-DB boot flakiness while preserving real ACID transactions, unique constraints, and exact decimal fidelity.

9. **Default to CPU-light 384-d hashing embeddings instead of bundling Sentence Transformers + CUDA.**
   - *Decided:* Ship deterministic 384-dimensional hashing vectors in the default Compose build and keep Sentence Transformers as an optional extra (`pyproject.toml`).
   - *Rejected:* Pulling PyTorch/CUDA dependencies into the default reviewer Docker image.
   - *Why:* The initial Docker build pulled heavy CUDA libraries onto a CPU laptop. Hashing keeps `docker compose up` fast and offline-ready, trading semantic recall for zero-weight reproducibility.

10. **Separate private-content erasure from immutable ledger/audit retention.**
    - *Decided:* Encrypt uploaded docs client-side with AES-GCM into private SeaweedFS and let users export/delete chat history, memory, and documents — while keeping financial ledger rows and append-only audit logs untouched.
    - *Rejected:* Letting a user's privacy-delete endpoint wipe purchase/SIP history or storing plaintext files in object storage.
    - *Why:* Supports meaningful user data deletion without allowing privacy controls to erase committed financial records.

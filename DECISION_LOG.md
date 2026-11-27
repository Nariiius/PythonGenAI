# Decision log

These are implementation trade-offs for this demo, not claims of production readiness.

1. **Treat the entered amount as GST-inclusive.** The deterministic domain uses `Decimal`, grosses up at 3%, rounds INR to paise with `ROUND_HALF_UP`, and rounds grams to four places. This matches the assignment example and preserves `gold value + GST = payable total`; the model never calculates money.

2. **Require an explicit confirmation after a quote.** Preview stores immutable terms and expiry; confirmation rechecks ownership, expiry, provider availability and the write-pause switch in the same database transaction as the ledger insert. This makes user intent reviewable and prevents chat text from directly creating a financial record.

3. **Persist idempotency at the database boundary.** Request identity is HMAC-digested and scoped by caller and operation; uniqueness and ledger constraints protect retries across processes. Omitted keys use deterministic fingerprints with short replay retention. The trade-off is extra tables and replay-erasure logic in exchange for durable retry safety.

4. **Use a five-minute price lock and fail closed for new transactions.** Informational answers may disclose a cached observation; a new commitment needs a provider observation or cache no older than the configured lock. Beyond that window, the API returns unavailable instead of inventing or silently refreshing quote terms.

5. **Let Gemini write the words; keep numbers, limits and actions in code.** Gemini composes answers to gold questions from a fixed fact list, rewords clarifications, and labels messages the keyword router cannot place. It cannot supply amounts, dates or tool calls, and money actions still need the confirm button. An output checker drops replies that add figures, links, predictions, advice to buy or claims of action, and the deterministic reply takes over. I first tried letting it pick only a fixed opener, which was safe and useless. The cost now is a rule-based checker that can reject a good answer, so some replies fall back to the canned text.

6. **Make the default runtime offline and CPU-light.** Compose uses a fixed-size hashing embedder so a clean checkout can start without downloading model weights or installing a CUDA stack. A local-only Sentence Transformers adapter is optional when a model snapshot is supplied. Hashing is reproducible but weaker for semantic and multilingual retrieval.

7. **Use SQLite and exact decimal strings for this single-node demo.** SQLite transactions and unique constraints are easy to inspect and reproduce locally. Monetary values are stored as text to avoid SQLite floating-point coercion. This keeps setup simple but does not provide multi-node write scaling or a managed database service.

8. **Encrypt document bytes before object storage.** AES-GCM encryption happens in the application and binds ciphertext to the owner and document identity. SeaweedFS stays on the private Compose network. This avoids exposing uploaded text in the object store, but the local key lifecycle and storage setup are demonstrations, not a managed key service.

9. **Separate private-content retention from financial history.** User conversations, preferences, replay payloads, and uploaded content can expire or be erased; the ledger and append-only audit trail are retained for this demo’s integrity checks. This makes privacy deletion meaningful without allowing a user-facing cleanup operation to rewrite committed financial history.

10. **Prefer inspectable local operations over hidden services.** JSONL traces, an audit outbox, and explicit backup/restore and retention commands make reviewer behavior observable. These tools are bounded and tested locally; they do not replace monitoring, scheduled backups, incident response, or operational access controls.

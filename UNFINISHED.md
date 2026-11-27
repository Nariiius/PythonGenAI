# Unfinished work and limits

This repository is a local assignment demo. The following items are not implemented or have not been verified:

- **Live gold pricing:** the provider is configured/demo data. No external market feed, vendor contract, feed reconciliation, or real-time market-data freshness has been tested.
- **Real financial execution:** purchases and SIP instalments only write simulated ledger rows. There is no payment rail, custodian, settlement, refund, tax reporting, or reconciliation with an external account.
- **Live Gemini quality:** model calls are not part of the automated suite. The checked chat and smoke paths use deterministic replies or fakes; real Gemini latency, quota behavior, Hindi/Hinglish quality, and model-version drift need a separately authorized live evaluation.
- **Production model retrieval:** the default 384-dimensional hashing embedder is deterministic but not a semantic language model. The optional Sentence Transformers adapter requires a locally supplied compatible model snapshot; no pretrained weights are bundled or downloaded at runtime.
- **Deployment scale and resilience:** the stack is single-node SQLite plus one local SeaweedFS service. It has no multi-replica coordination, managed database/object storage, failover, production alerting, or tested disaster-recovery schedule.
- **Key lifecycle:** local token and document-encryption keys are generated for the demo and persisted in its data volume. Managed KMS/HSM integration, rotation, revocation, and recovery after key loss are not implemented.
- **Security/compliance assurance:** the control notes are an engineering crosswalk only. There is no independent penetration test, formal threat-model review, audit evidence package, certification, or legal assessment.
- **Offline chat coverage:** keyless chat is rule-based. Q&A has specific answers only for GST and fees, selling or withdrawal, and SEBI regulation; every other gold question gets the general risk answer. Replies are English or Roman-script Hinglish, so Devanagari input is understood but answered in Roman script. Amounts in words are limited to a number word followed by hundred, thousand, lakh, sau or hazaar (for example `ek hazaar`, `twenty five thousand`); other forms ask for a clear amount. SIP start dates accept `YYYY-MM-DD`, today, tomorrow, yesterday and `5 March 2027` styles; words like `next Monday` or `kal` ask for a clear date. A message that mixes a SIP and a purchase asks which to start first.
- **Full assignment evaluation:** the repository contains message and sequence fixtures plus unit/integration tests, but the local verification commands are not an external evaluator and do not establish correctness for every unseen prompt or call sequence.
- **Public release tasks:** deployment, public repository publishing, a walkthrough video, and any hiring-submission material remain outside this local code verification.

The current reproducible checks are `ruff check .`, `pytest -q`, and the local `make verify` / `make test` Compose flow. Passing them is evidence for those exact tests and environment only.

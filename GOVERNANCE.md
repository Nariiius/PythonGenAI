# Governance and control crosswalk

This is a design aid for a local demo, not a compliance assessment, legal opinion, certification, or evidence that any control framework is satisfied. The “implemented evidence” column points to behavior that can be inspected or tested; the gaps matter as much as the mappings.

| Framework / topic | Relevant implementation evidence | Material gap |
|---|---|---|
| SOC 2 trust services concepts | Role-based buyer/operator access, request and audit events, SQLite constraints, backup/restore checks, and deterministic tests. | No organization-wide control owner, access review, production monitoring, incident program, auditor evidence, or SOC 2 examination. |
| ISO/IEC 27001 information security management | Encrypted document objects, hashed bearer credentials, restricted Compose networking, retention, and documented operational limits. | No ISMS, risk register, supplier review, formal access recertification, certified management system, or independent audit. |
| ISO/IEC 42001 AI management | Explicit model boundary, deterministic financial controls, prompt/output checks, fallback behavior, model-mode logs, and AI disclosure. | No organizational AI management system, lifecycle approvals, impact assessment process, provider assurance, or systematic model monitoring. |
| NIST AI RMF concepts | Identified model use and limits, bounded input/output handling, deterministic comparison and transaction paths, tests, and recorded failure corrections. | No formal Govern/Map/Measure/Manage program, broad stakeholder review, representative quality benchmark, red-team evaluation, or continuous risk monitoring. |
| GDPR-style privacy principles | Owner-scoped records, export and deletion endpoints, configurable retention, encrypted document content, minimal feedback review, and replay erasure. | No jurisdictional applicability analysis, data-subject request operations, DPIA, processor agreements, breach process, or independent verification of every storage/logging path. |
| EU AI Act readiness concepts | Model use is limited to wording; financial values and actions are deterministic; model use and fallback are observable. | No applicability/classification determination, conformity assessment, required notices or technical documentation analysis, or legal review. |

## Evidence available in this repository

- `tests/` covers authentication, owner isolation, exact calculations, replay behavior, price outages, log redaction, document encryption/retention, backup restore, and model output boundaries.
- `make verify` exercises the local Compose deployment, including an encrypted object round trip, a simulated purchase replay, due SIP charges, an outage rejection, and a user trace.
- `AI_DISCLOSURE.md` records model boundaries and specific implementation corrections; `UNFINISHED.md` records material unverified areas.

Use this table to identify review questions and evidence to gather. Do not present it as a claim of certification or regulatory compliance.

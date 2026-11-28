# AI Disclosure

## 1. How I Worked With AI Tools

I drove the product analysis, architecture, domain invariants, and verification criteria, and used coding agents inside **MonoCode** (**Codex**, **Gemini**, **Claude**, and **OpenCode**) as pair programmers to accelerate implementation, tests, and refactors.

- **What I did directly:**
  - Researched Simplify Money and Kuber.AI, made the live Task 1 ₹10 purchase on iOS, shared the app with three friends, and documented one completed referral and two drop-offs. I flagged the digital-gold regulation claim and the outdated tax answer in the teardown.
  - Designed the system boundaries: deterministic `Decimal` 3% GST gross-up, SQLite `TEXT` storage + unique idempotency constraints, 5-minute fail-closed price lock, Day-31 SIP clamping, and JSONL logs-only tracing.
  - Tested live multi-turn chats interactively — calling out when the early assistant behaved like an `"if/else"` script (`opener-only` mode) instead of real Gemini Flash conversation, flagging repetitive phrasing and `"ok"`/`"yes"` lockouts, and directing targeted audit sweeps.
  - Reviewed diffs, ran `pytest` / `ruff` / `make verify`, and enforced incremental feature commits across milestone branches.
- **What AI agents assisted with:**
  - Scaffolding FastAPI routers, SQLite migrations, SeaweedFS/AES-GCM wiring, and the vanilla JS reviewer dashboard.
  - Drafting unit, integration, concurrency, and opt-in live Gemini tests and iterating on parser and guardrail fixes under my review.

---

## 2. Runtime AI Scope

`GeminiFlashTextGenerator` (`app/agent/gemini.py`) has **no tools, no database access, and never computes money**:
- Composes natural English / Roman-script Hinglish answers to gold questions from a fixed approved fact list + previous reply.
- Rewords clarifications/declines and classifies ambiguous utterances when the deterministic keyword router cannot place them.
- Deterministic checks validate the replies and intent labels. The app falls back to a deterministic reply if a key is missing, the adapter exhausts its call budget, or validation fails.

---

## 3. Concrete Cases Where AI Output Was Wrong or Worse (Before vs. After)

### Case 1 — Over-restricted `"if/else"` Gemini wrapper + broken 4-second API timeout (`291177b`, `a244fc0`)
- **Before (AI's initial implementation):** Because I asked for deterministic math, the AI over-applied the constraint and locked Gemini to picking one of **two canned opening phrases** while Python templates printed the rest. Worse, it set the `google-genai` HTTP timeout to `4s`, which the real Gemini API rejects (minimum allowed deadline is **10s**), silently swallowing the error into offline templates on every live call. Unit tests with mocked clients passed and hid both bugs.
- **After (what I caught & changed):** After testing live and seeing every reply read identically, we deleted `opener-only` mode and switched to fact-grounded composition with fallback models. The HTTP client deadline has a 10-second floor. The app applies its own configurable eight-second total wait budget and starts a backup model after 2.5 seconds by default. We also added opt-in `RUN_LIVE_LLM=1` tests.

### Case 2 — Signed word numbers bypassed negative-amount rejection (`631e44b` → `c4244f0`)
- **Before (AI's parser):** `"Buy gold worth minus five hundred rupees"` checked for `-` *before* expanding `"five hundred"` to `500`, turning a negative request into a confirmable **₹500.00** purchase proposal:
  ```python
  normalized = re.sub(r"\b(?:minus|negative)\s+(?=₹?\s*[0-9])", "-", normalized)
  normalized = re.sub(r"-\s+(?=₹?\s*[0-9])", "-", normalized)
  normalized = _expand_scaled_amounts(normalized)
  ```
- **After (fixed in `app/agent/slots.py`, `_normalize_amount`):** Expanded `_SCALED_WORDS` and `_SCALED_DIGITS` **before** applying `_NEGATIVE_PREFIX`:
  ```python
  # After (app/agent/slots.py lines 139-140):
  expanded = _SCALED_WORDS.sub(words, _SCALED_DIGITS.sub(digits, cleaned))
  return _NEGATIVE_PREFIX.sub("-", expanded)
  ```
  Verified with a regression test asserting below-minimum rejection and zero proposals written to SQLite.

### Case 3 — `"14.56% GST"` unit leak (`2fc62ed`) & `"24k"` parsed as `₹24,000` (`aaa590b`)
- **Before (AI's guard & slot rules):**
  - `answer_guard.py` checked only whether digits appeared in the approved facts. A reply saying `"Digital gold purchases incur GST at 14.56%"` passed because `₹14.56` appears as the tax in the ₹500 worked example.
  - Meanwhile, `_SCALED_DIGITS` matched `<number>k`, so `"Buy 24k gold"` proposed a **₹24,000.00** purchase.
- **After:**
  - Bound percentages in `app/agent/answer_guard.py` (`_APPROVED_GST_RATE`) strictly to `3%` with GST wording (`2fc62ed`).
  - Added `_KARAT` exclusion in `app/agent/slots.py` (lines 118–126) so `24k`/`22kt`/`18 carat` are stripped unless tied to an explicit rupee marker (`₹24k`, `rs 24k`).

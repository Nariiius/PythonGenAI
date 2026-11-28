"use strict";

let bearerToken = "";
let userId = "";
let conversationId = "";
let sessionGeneration = 0;
let pendingChat = null;
const actionRequests = new Map();
const chatSipActions = [];
// A null entry marks a withdrawn proposal, including if its turn is replayed.
const proposalButtons = new Map();

// In open demo mode the server accepts these names instead of a token.
const DEMO_USERS = new Set(["buyer_a", "buyer_b"]);

const byId = (id) => document.getElementById(id);

function resetAccount() {
  sessionGeneration += 1;
  bearerToken = "";
  userId = "";
  conversationId = "";
  pendingChat = null;
  actionRequests.clear();
  chatSipActions.length = 0;
  proposalButtons.clear();
  byId("token").value = "";
  byId("message").value = "";
  byId("message").disabled = true;
  byId("messages").replaceChildren();
  byId("ledger").textContent = "Connect to load your activity.";
  byId("sips").textContent = "No SIPs loaded.";
  byId("connection").textContent = "Not connected";
  byId("send").disabled = true;
  byId("send").textContent = "Send";
  byId("refresh").disabled = true;
  byId("disconnect").disabled = true;
  return sessionGeneration;
}

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function retryable(error) {
  return !(error instanceof ApiError)
    || [408, 425, 429].includes(error.status)
    || error.status >= 500;
}

function postOptions(request) {
  return {
    method: "POST",
    headers: { "Idempotency-Key": request.key },
    body: request.body,
  };
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (DEMO_USERS.has(bearerToken)) headers.set("X-Demo-User", bearerToken);
  else headers.set("Authorization", `Bearer ${bearerToken}`);
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  const payload = response.headers.get("content-type")?.includes("json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const message = typeof payload === "object" ? payload.error?.message : payload;
    throw new ApiError(response.status, message || `Request failed (${response.status})`);
  }
  return payload;
}

function addLine(kind, text) {
  const line = document.createElement("p");
  line.className = `message ${kind}`;
  line.textContent = text;
  byId("messages").append(line);
  line.scrollIntoView({ block: "nearest" });
  return line;
}

function addAction(line, action, { trackSip = false } = {}) {
  const session = sessionGeneration;
  const proposals = { confirm_purchase: "/purchases", confirm_sip: "/sips" };
  const transition = { pause_sip: "pause", resume_sip: "resume", cancel_sip: "cancel" }[action.kind];
  const path = proposals[action.kind]
    || (transition && `/sips/${encodeURIComponent(action.sip_id)}/${transition}`);
  if (!path) return;
  const body = JSON.stringify(proposals[action.kind]
    ? { proposal_id: action.proposal_id }
    : { expected_version: action.expected_version });
  const identity = `${path}:${body}`;
  const proposalId = action.proposal_id;
  const revoked = () => proposalButtons.get(proposalId) === null;
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = action.label;
  button.disabled = revoked() || Boolean(actionRequests.get(identity)?.finished);
  if (proposalId && !revoked()) {
    if (!proposalButtons.has(proposalId)) proposalButtons.set(proposalId, []);
    proposalButtons.get(proposalId).push(button);
  }
  if (trackSip && action.sip_id) chatSipActions.push({ button, action });
  button.addEventListener("click", async () => {
    if (session !== sessionGeneration || !userId || revoked()) return;
    let request = actionRequests.get(identity);
    if (request?.sending || request?.finished) return;
    if (!request) {
      if (transition === "cancel" && !window.confirm("Cancel this SIP? Future instalments will stop.")) return;
      request = { key: crypto.randomUUID(), body };
      actionRequests.set(identity, request);
    }
    request.sending = true;
    button.disabled = true;
    try {
      const result = await api(path, postOptions(request));
      if (session !== sessionGeneration) return;
      request.finished = true;
      addLine("assistant", result.status === "committed"
        ? `Purchase recorded. ${result.breakdown.total_inr} INR · ${result.breakdown.grams} g`
        : `SIP ${result.status}. Next run: ${result.next_run_date || "none"}`);
    } catch (error) {
      if (session !== sessionGeneration) return;
      request.finished = !retryable(error);
      if (!request.finished) button.textContent = `Retry ${action.label.toLowerCase()}`;
      addLine("error", error.message);
      return;
    } finally {
      request.sending = false;
      button.disabled = revoked() || Boolean(request.finished);
    }
    try {
      await refreshAccount(session);
    } catch (error) {
      if (session === sessionGeneration) addLine("error", error.message);
    }
  });
  line.append(button);
}

function showTurn(turn) {
  const withdrawn = turn.revoked_proposal_id;
  if (withdrawn) {
    for (const button of proposalButtons.get(withdrawn) || []) button.disabled = true;
    proposalButtons.set(withdrawn, null);
  }
  const line = addLine("assistant", turn.reply);
  const modelLabels = {
    model_assisted: "Gemini",
    offline_fallback: "Deterministic fallback",
    offline: "Deterministic response",
  };
  const mode = document.createElement("small");
  mode.className = "muted";
  mode.textContent = ` · ${modelLabels[turn.model_mode] || "Deterministic response"}`;
  line.append(mode);
  const proposal = turn.proposal;
  let approval = line;
  if (proposal?.kind === "purchase") {
    const terms = proposal.breakdown;
    const price = proposal.price;
    const priceSources = {
      configured: "Configured demo rate",
      cache_within_lock: "Cached rate within the price lock",
    };
    const rate = priceSources[price.price_source] || price.price_source;
    approval = addLine("detail", [
      `Total ₹${terms.total_inr} · gold ₹${terms.gold_value_inr} · GST ₹${terms.gst_inr} · ${terms.grams} g`,
      `${rate} · ₹${terms.buy_price_per_gram}/g · observed ${price.observed_at}`,
      `Confirm before ${proposal.expires_at}`,
    ].join("\n"));
  } else if (proposal?.kind === "sip") {
    const start = proposal.adjusted
      ? `Starts ${proposal.start_date} · adjusted from ${proposal.requested_start_date}`
      : `Starts ${proposal.start_date}`;
    approval = addLine("detail", [
      `₹${proposal.total_inr} per ${proposal.frequency} instalment`,
      start,
      `Next instalments ${proposal.next_dates.join(", ")}`,
      `Confirm before ${proposal.expires_at}`,
    ].join("\n"));
  }
  for (const action of turn.actions || []) addAction(approval, action, { trackSip: true });
  for (const citation of turn.citations || []) {
    const source = document.createElement("a");
    source.href = citation.url;
    source.target = "_blank";
    source.rel = "noopener noreferrer";
    source.textContent = `${citation.title} · checked ${citation.checked_date}`;
    line.append(source);
  }
}

async function refreshAccount(session = sessionGeneration) {
  if (session !== sessionGeneration || !userId) return;
  const [ledger, sips] = await Promise.all([
    api(`/users/${encodeURIComponent(userId)}/ledger?limit=20`),
    api("/sips?limit=50"),
  ]);
  if (session !== sessionGeneration) return;
  const ledgerNode = byId("ledger");
  ledgerNode.replaceChildren();
  if (!ledger.items.length) ledgerNode.textContent = "No ledger entries yet.";
  for (const entry of ledger.items) {
    const row = document.createElement("p");
    row.textContent = `${entry.kind}: ₹${entry.breakdown.total_inr} · ${entry.breakdown.grams} g · ${entry.committed_at}`;
    ledgerNode.append(row);
  }
  const sipNode = byId("sips");
  sipNode.replaceChildren();
  if (!sips.items.length) sipNode.textContent = "No SIPs yet.";
  for (const sip of sips.items) {
    const row = document.createElement("p");
    row.textContent = `${sip.frequency} ₹${sip.total_inr} · ${sip.status} · next ${sip.next_run_date || "none"}`;
    sipNode.append(row);
    if (sip.status === "active") addAction(row, { kind: "pause_sip", label: "Pause", sip_id: sip.sip_id, expected_version: sip.version });
    if (sip.status === "paused") addAction(row, { kind: "resume_sip", label: "Resume", sip_id: sip.sip_id, expected_version: sip.version });
    if (sip.status !== "cancelled") addAction(row, { kind: "cancel_sip", label: "Cancel", sip_id: sip.sip_id, expected_version: sip.version });
  }
  const sipsById = new Map(sips.items.map((sip) => [sip.sip_id, sip]));
  for (const entry of chatSipActions) {
    const current = sipsById.get(entry.action.sip_id);
    if (!current) continue;
    const expectedStatus = { pause_sip: "active", resume_sip: "paused" }[entry.action.kind];
    const valid = current.version === entry.action.expected_version
      && (expectedStatus ? current.status === expectedStatus : current.status !== "cancelled");
    if (!valid) entry.button.disabled = true;
  }
}

const CONNECT_HINT = "Not connected yet. Paste a buyer token above and press Connect, "
  + "or type buyer_a if open demo mode is on.";

async function connectAs(candidate, { automatic = false } = {}) {
  const session = resetAccount();
  bearerToken = candidate;
  byId("connection").textContent = "Connecting…";
  byId("disconnect").disabled = false;
  try {
    const identity = await api("/me");
    if (session !== sessionGeneration) return;
    userId = identity.user_id;
    byId("connection").textContent = DEMO_USERS.has(candidate)
      ? `Connected as ${candidate}`
      : `Connected as ${identity.role}`;
    byId("send").disabled = false;
    byId("message").disabled = false;
    byId("refresh").disabled = false;
  } catch (error) {
    if (session === sessionGeneration) {
      resetAccount();
      addLine(automatic ? "assistant" : "error", automatic ? CONNECT_HINT : error.message);
    }
    return;
  }
  try {
    await refreshAccount(session);
  } catch (error) {
    if (session === sessionGeneration) addLine("error", error.message);
  }
}

byId("connect").addEventListener("click", async () => {
  const candidate = byId("token").value.trim();
  if (!candidate) {
    addLine("error", CONNECT_HINT);
    return;
  }
  await connectAs(candidate);
});

byId("disconnect").addEventListener("click", resetAccount);
byId("refresh").addEventListener("click", async () => {
  const session = sessionGeneration;
  try {
    await refreshAccount(session);
  } catch (error) {
    if (session === sessionGeneration) addLine("error", error.message);
  }
});
byId("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!userId || pendingChat?.sending) return;
  const input = byId("message");
  const send = byId("send");
  const session = sessionGeneration;
  if (!pendingChat) {
    const message = input.value.trim();
    if (!message) return;
    pendingChat = {
      key: crypto.randomUUID(),
      body: JSON.stringify({ message, conversation_id: conversationId || null }),
    };
    input.value = "";
    addLine("user", message);
  }
  const request = pendingChat;
  request.sending = true;
  input.disabled = true;
  send.disabled = true;
  try {
    const result = await api("/chat", postOptions(request));
    if (session !== sessionGeneration) return;
    conversationId = result.conversation_id;
    showTurn(result);
    pendingChat = null;
  } catch (error) {
    if (session !== sessionGeneration) return;
    if (!retryable(error)) pendingChat = null;
    addLine("error", error.message);
  } finally {
    if (session === sessionGeneration) {
      request.sending = false;
      input.disabled = Boolean(pendingChat);
      send.disabled = false;
      send.textContent = pendingChat ? "Retry" : "Send";
    }
  }
});

// Open demo mode needs no token, so start connected as the first demo buyer when possible.
connectAs("buyer_a", { automatic: true });

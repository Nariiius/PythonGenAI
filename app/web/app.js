"use strict";

let bearerToken = "";
let userId = "";
let conversationId = "";
let sessionGeneration = 0;

const byId = (id) => document.getElementById(id);

function resetAccount() {
  sessionGeneration += 1;
  bearerToken = "";
  userId = "";
  conversationId = "";
  byId("token").value = "";
  byId("message").value = "";
  byId("messages").replaceChildren();
  byId("ledger").textContent = "Connect to load your activity.";
  byId("sips").textContent = "No SIPs loaded.";
  byId("connection").textContent = "Not connected";
  byId("send").disabled = true;
  byId("refresh").disabled = true;
  byId("disconnect").disabled = true;
  return sessionGeneration;
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("Authorization", `Bearer ${bearerToken}`);
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  const payload = response.headers.get("content-type")?.includes("json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const message = typeof payload === "object" ? payload.error?.message : payload;
    throw new Error(message || `Request failed (${response.status})`);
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

function addAction(line, action) {
  const session = sessionGeneration;
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = action.label;
  button.addEventListener("click", async () => {
    if (session !== sessionGeneration || !userId) return;
    button.disabled = true;
    try {
      let path;
      let body;
      if (action.kind === "confirm_purchase") {
        path = "/purchases";
        body = { proposal_id: action.proposal_id };
      } else if (action.kind === "confirm_sip") {
        path = "/sips";
        body = { proposal_id: action.proposal_id };
      } else if (action.kind === "pause_sip") {
        path = `/sips/${encodeURIComponent(action.sip_id)}/pause`;
        body = { expected_version: action.expected_version };
      } else if (action.kind === "resume_sip") {
        path = `/sips/${encodeURIComponent(action.sip_id)}/resume`;
        body = { expected_version: action.expected_version };
      } else if (action.kind === "cancel_sip") {
        if (!window.confirm("Cancel this SIP? Future instalments will stop.")) return;
        path = `/sips/${encodeURIComponent(action.sip_id)}/cancel`;
        body = { expected_version: action.expected_version };
      } else {
        throw new Error("This action is not supported by the demo.");
      }
      const result = await api(path, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify(body),
      });
      if (session !== sessionGeneration) return;
      addLine("assistant", result.status === "committed"
        ? `Purchase recorded. ${result.breakdown.total_inr} INR · ${result.breakdown.grams} g`
        : result.sip_id ? `SIP ${result.status}. Next run: ${result.next_run_date || "none"}`
          : `SIP status: ${result.status}`);
      await refreshAccount(session);
    } catch (error) {
      if (session === sessionGeneration) addLine("error", error.message);
    } finally {
      button.disabled = false;
    }
  });
  line.append(button);
}

function showTurn(turn) {
  const line = addLine("assistant", turn.reply);
  const modelLabels = {
    model_assisted: "Gemini wording",
    offline_fallback: "Deterministic fallback",
    offline: "Deterministic response",
  };
  const mode = document.createElement("small");
  mode.className = "muted";
  mode.textContent = ` · ${modelLabels[turn.model_mode] || "Deterministic response"}`;
  line.append(mode);
  if (turn.proposal?.kind === "purchase") {
    const b = turn.proposal.breakdown;
    addLine("detail", `Quote ${b.total_inr}: gold ${b.gold_value_inr} + GST ${b.gst_inr}; ${b.grams} g`);
  } else if (turn.proposal?.kind === "sip") {
    addLine("detail", `${turn.proposal.frequency} SIP from ${turn.proposal.start_date}; next dates ${turn.proposal.next_dates.join(", ")}`);
  }
  for (const action of turn.actions || []) addAction(line, action);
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
}

byId("connect").addEventListener("click", async () => {
  const candidate = byId("token").value.trim();
  if (!candidate) return;
  const session = resetAccount();
  bearerToken = candidate;
  byId("connection").textContent = "Connecting…";
  byId("disconnect").disabled = false;
  try {
    const identity = await api("/me");
    if (session !== sessionGeneration) return;
    userId = identity.user_id;
    byId("connection").textContent = `Connected as ${identity.role}`;
    byId("send").disabled = false;
    byId("refresh").disabled = false;
  } catch (error) {
    if (session === sessionGeneration) {
      resetAccount();
      addLine("error", error.message);
    }
    return;
  }
  try {
    await refreshAccount(session);
  } catch (error) {
    if (session === sessionGeneration) addLine("error", error.message);
  }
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
  const input = byId("message");
  const message = input.value.trim();
  if (!message || !userId) return;
  const session = sessionGeneration;
  input.value = "";
  addLine("user", message);
  try {
    const turn = await api("/chat", {
      method: "POST",
      headers: { "Idempotency-Key": crypto.randomUUID() },
      body: JSON.stringify({ message, conversation_id: conversationId || null }),
    });
    if (session !== sessionGeneration) return;
    conversationId = turn.conversation_id;
    showTurn(turn);
  } catch (error) {
    if (session === sessionGeneration) addLine("error", error.message);
  }
});

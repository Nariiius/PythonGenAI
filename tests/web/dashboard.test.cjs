"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class Element {
  children = [];
  listeners = new Map();
  value = "";
  disabled = false;
  text = "";

  set textContent(value) {
    this.text = value;
    this.children = [];
  }

  get textContent() {
    return this.text + this.children.map((child) => child.textContent).join("");
  }

  append(child) { this.children.push(child); }
  replaceChildren() { this.textContent = ""; }
  scrollIntoView() {}
  addEventListener(event, listener) { this.listeners.set(event, listener); }
  dispatch(event) { return this.listeners.get(event)({ preventDefault() {} }); }
}

function loadDashboard(fetch) {
  const controls = new Map();
  const id = (key) => {
    if (!controls.has(key)) controls.set(key, new Element());
    return controls.get(key);
  };
  let sequence = 0;
  vm.runInNewContext(
    fs.readFileSync(path.join(__dirname, "../../app/web/app.js"), "utf8"),
    {
      document: { getElementById: id, createElement: () => new Element() },
      Headers, fetch,
      crypto: { randomUUID: () => `key-${++sequence}` },
      window: { confirm: () => true },
    },
  );
  return {
    id,
    connect(token) {
      id("token").value = token;
      return id("connect").dispatch("click");
    },
    chat(message) {
      id("message").value = message;
      return id("chat-form").dispatch("submit");
    },
  };
}

const json = (payload, status = 200) => Response.json(payload, { status });
const turn = (conversation, reply) => ({
  conversation_id: conversation,
  reply,
  actions: [],
  citations: [],
});

test("changing accounts clears visible and pending state", async () => {
  let resolvePrevious;
  const chatCalls = [];
  const screen = loadDashboard((url, options) => {
    const token = options.headers.get("Authorization").split(" ")[1];
    if (url === "/me") {
      if (token === "invalid") return json({ error: { message: "Invalid token" } }, 401);
      return json({ user_id: token, role: "buyer" });
    }
    if (url.startsWith("/users/")) {
      return json({
        items: [{
          kind: `receipt-${token}`,
          breakdown: { total_inr: "500.00", grams: "0.0625" },
        }],
      });
    }
    if (url.startsWith("/sips")) return json({ items: [] });
    const body = JSON.parse(options.body);
    chatCalls.push({ token, body });
    if (body.message === "Delayed message") {
      return new Promise((resolve) => { resolvePrevious = resolve; });
    }
    return json(turn(`conversation-${token}`, `private answer for ${token}`));
  });

  await screen.connect("buyer-a");
  await screen.chat("Hello A");
  const delayed = screen.chat("Delayed message");
  assert.equal(chatCalls.at(-1).body.conversation_id, "conversation-buyer-a");
  const switching = screen.connect("buyer-b");
  assert.equal(screen.id("messages").textContent, "");
  await switching;
  resolvePrevious(json(turn("conversation-buyer-a", "late private answer")));
  await delayed;
  assert.equal(screen.id("messages").textContent, "");
  assert.match(screen.id("ledger").textContent, /receipt-buyer-b/);
  await screen.chat("Hello B");
  assert.equal(chatCalls.at(-1).body.conversation_id, null);

  await screen.connect("invalid");
  assert.doesNotMatch(screen.id("messages").textContent, /private answer/);
  assert.doesNotMatch(screen.id("ledger").textContent, /receipt-buyer/);
  assert.equal(screen.id("send").disabled, true);
  assert.equal(screen.id("connection").textContent, "Not connected");
});

test("buyer sees exact terms alongside each confirmation button", async () => {
  const shared = {
    expires_at: "2027-02-01T00:05:00Z",
    start_date: "2027-02-01",
    requested_start_date: "2027-01-31",
    adjusted: true,
    frequency: "daily",
    next_dates: ["2027-02-01", "2027-02-02", "2027-02-03"],
  };
  const screen = loadDashboard((url, options) => {
    if (url === "/me") return json({ user_id: "a", role: "buyer" });
    if (url !== "/chat") return json({ items: [] });
    const { message } = JSON.parse(options.body);
    const proposal = message.startsWith("SIP") ? {
      ...shared, kind: "sip", total_inr: message.split(" ")[1],
    } : {
      ...shared,
      kind: "purchase",
      breakdown: {
        total_inr: "500.00", gold_value_inr: "485.44", gst_inr: "14.56",
        grams: "0.0625", buy_price_per_gram: "7768.00",
      },
      price: { price_source: "cache_within_lock", observed_at: "2027-02-01T00:00:00Z" },
    };
    return json({
      ...turn("chat-a", "Review"),
      proposal,
      actions: [{ kind: `confirm_${proposal.kind}`, label: "Confirm" }],
    });
  });
  await screen.connect("a");
  for (const amount of ["50.00", "500.00"]) {
    await screen.chat(`SIP ${amount}`);
    const card = screen.id("messages").children.at(-1);
    assert.ok(card.textContent.includes(`₹${amount} per daily instalment`));
    assert.match(card.textContent, /adjusted from 2027-01-31/);
    assert.equal(card.children[0].textContent, "Confirm");
  }
  await screen.chat("Purchase");
  const card = screen.id("messages").children.at(-1);
  assert.match(card.textContent, /₹500.00 · gold ₹485.44 · GST ₹14.56 · 0.0625 g/);
  assert.match(card.textContent, /Cached rate within the price lock · ₹7768.00\/g/);
  assert.match(card.textContent, /observed 2027-02-01T00:00:00Z/);
  assert.match(card.textContent, /Confirm before 2027-02-01T00:05:00Z/);
  assert.equal(card.children[0].textContent, "Confirm");
});

test("withdrawal disables the original proposal button and any replayed copy", async () => {
  const requests = [];
  const original = {
    ...turn("chat-a", "Review"),
    actions: [{ kind: "confirm_purchase", label: "Confirm purchase", proposal_id: "old" }],
  };
  const screen = loadDashboard((url, options) => {
    if (url === "/me") return json({ user_id: "a", role: "buyer" });
    if (url !== "/chat") {
      if (url === "/purchases") requests.push(JSON.parse(options.body));
      return json({ items: [] });
    }
    if (JSON.parse(options.body).message === "Make it 800") {
      return json({
        ...turn("chat-a", "Review the updated amount"),
        revoked_proposal_id: "old",
        actions: [{ kind: "confirm_purchase", label: "Confirm purchase", proposal_id: "new" }],
      });
    }
    return json(original);
  });
  const lastButton = () => screen.id("messages").children.at(-1).children.at(-1);
  await screen.connect("a");
  await screen.chat("Buy 500 rupees of gold");
  const originalButton = lastButton();
  assert.equal(originalButton.disabled, false);
  await screen.chat("Make it 800");
  assert.equal(originalButton.disabled, true);
  assert.equal(lastButton().disabled, false);
  await originalButton.dispatch("click");
  await screen.chat("Replay previous turn");
  assert.equal(lastButton().disabled, true);
  await lastButton().dispatch("click");
  assert.deepEqual(requests, []);
});

test("lost chat and purchase responses retry exactly the same bodies and keys", async () => {
  const committed = new Map();
  const calls = { "/chat": [], "/purchases": [] };
  const screen = loadDashboard((url, options) => {
    if (url === "/me") return json({ user_id: "a", role: "buyer" });
    if (!calls[url]) return json({ items: [] });
    const key = options.headers.get("Idempotency-Key");
    calls[url].push({ key, body: options.body });
    if (committed.has(key)) return json(committed.get(key));
    const receipt = {
      status: "committed",
      ledger_tx_id: "only-receipt",
      breakdown: { total_inr: "500.00", grams: "0.0625" },
    };
    const result = url === "/chat" ? {
      ...turn("only-conversation", "Review your proposal"),
      actions: [{ kind: "confirm_purchase", label: "Confirm purchase", proposal_id: "only-proposal" }],
    } : receipt;
    committed.set(key, result);
    throw new TypeError("Connection lost after server commit");
  });

  await screen.connect("a");
  await screen.chat("Buy ₹500 of gold");
  assert.equal(screen.id("send").textContent, "Retry");
  await screen.id("chat-form").dispatch("submit");
  assert.equal(screen.id("send").textContent, "Send");
  assert.deepEqual(calls["/chat"][0], calls["/chat"][1]);

  const button = screen.id("messages").children.at(-1).children.at(-1);
  await button.dispatch("click");
  assert.equal(button.textContent, "Retry confirm purchase");
  await button.dispatch("click");
  assert.deepEqual(calls["/purchases"][0], calls["/purchases"][1]);
  assert.equal(committed.size, 2);
  assert.match(screen.id("messages").textContent, /Purchase recorded/);
  assert.equal(button.disabled, true);
});

test("a demo user name is sent as X-Demo-User and never as a bearer token", async () => {
  const seen = [];
  const screen = loadDashboard((url, options) => {
    seen.push({
      demo: options.headers.get("X-Demo-User"),
      auth: options.headers.get("Authorization"),
    });
    if (url === "/me") return json({ user_id: "a", role: "buyer" });
    return json({ items: [] });
  });
  await screen.connect("buyer_a");
  assert.ok(seen.length >= 3);
  for (const request of seen) assert.deepEqual(request, { demo: "buyer_a", auth: null });
  await screen.connect("not-a-demo-user");
  assert.deepEqual(seen.at(-1), { demo: null, auth: "Bearer not-a-demo-user" });
});

const settle = () => new Promise((resolve) => setImmediate(resolve));

test("the page connects itself as buyer_a when open demo mode is on", async () => {
  const seen = [];
  const screen = loadDashboard((url, options) => {
    seen.push({ url, demo: options.headers.get("X-Demo-User") });
    if (url === "/me") return json({ user_id: "a", role: "buyer" });
    return json({ items: [] });
  });
  await settle();
  assert.deepEqual(seen[0], { url: "/me", demo: "buyer_a" });
  assert.equal(screen.id("connection").textContent, "Connected as buyer_a");
  assert.equal(screen.id("send").disabled, false);
  assert.equal(screen.id("message").disabled, false);
});

test("without open demo mode the page says how to connect instead of staying silent", async () => {
  const screen = loadDashboard(() => json({ error: { message: "A valid token is required" } }, 401));
  await settle();
  assert.equal(screen.id("send").disabled, true);
  assert.equal(screen.id("connection").textContent, "Not connected");
  assert.match(screen.id("messages").textContent, /Paste a buyer token above and press Connect/);
  screen.id("messages").replaceChildren();
  await screen.connect("");
  assert.match(screen.id("messages").textContent, /Paste a buyer token above and press Connect/);
});

test("unavailable 200 turns keep chat unlocked and sidebar SIP actions disable stale chat buttons", async () => {
  let sipsPayload = [{
    sip_id: "sip-1",
    frequency: "weekly",
    total_inr: "100.00",
    status: "active",
    version: 1,
    next_run_date: "2026-12-01",
  }];
  const screen = loadDashboard((url, options) => {
    if (url === "/me") return json({ user_id: "a", role: "buyer" });
    if (url.startsWith("/users/")) return json({ items: [] });
    if (url.startsWith("/sips/sip-1/pause")) {
      sipsPayload = [{ ...sipsPayload[0], status: "paused", version: 2 }];
      return json(sipsPayload[0]);
    }
    if (url.startsWith("/sips")) return json({ items: sipsPayload });
    const { message } = JSON.parse(options.body);
    if (message === "What is the gold rate today?") {
      return json({
        ...turn("chat-1", "Price unavailable."),
        outcome: "unavailable",
        model_mode: "offline",
      });
    }
    return json({
      ...turn("chat-1", "Review pause."),
      actions: [{ kind: "pause_sip", label: "Pause ₹100.00 weekly", sip_id: "sip-1", expected_version: 1 }],
    });
  });
  await screen.connect("a");
  await screen.chat("What is the gold rate today?");
  assert.equal(screen.id("message").disabled, false);
  assert.equal(screen.id("send").textContent, "Send");

  await screen.chat("Pause my SIP");
  const chatButton = screen.id("messages").children.at(-1).children.at(-1);
  assert.equal(chatButton.disabled, false);
  const sidebarPause = screen.id("sips").children[0].children[0];
  await sidebarPause.dispatch("click");
  assert.equal(chatButton.disabled, true);
});

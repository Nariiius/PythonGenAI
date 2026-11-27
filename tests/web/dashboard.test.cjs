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

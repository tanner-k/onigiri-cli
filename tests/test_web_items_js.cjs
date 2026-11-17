// Run with `node tests/test_web_items_js.cjs`; only Node built-ins are used.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const callbacks = [];
const fields = new Map([
  ["title", "A draft"], ["body", "Unsent details"], ["priority", "2"],
  ["due", ""], ["project_slug", "DRAFT"],
]);
const button = { disabled: false, textContent: "Create project" };
const status = { hidden: true, textContent: "" };
const form = {
  dataset: { mode: "create", kind: "project" },
  querySelector(selector) {
    return selector === 'button[type="submit"]' ? button : status;
  },
  addEventListener(name, callback) {
    if (name === "submit") this.submit = callback;
  },
};
const requests = [];
let finishRequest;
let navigation;
const context = {
  document: {
    addEventListener(name, callback) { if (name === "DOMContentLoaded") callbacks.push(callback); },
    querySelector(selector) { return selector === ".item-editor" ? form : null; },
    querySelectorAll() { return []; },
    getElementById() { return null; },
  },
  FormData: class { get(name) { return fields.get(name); } },
  fetch(url, options) {
    requests.push({ url, options });
    return new Promise((resolve) => { finishRequest = resolve; });
  },
  window: { location: { assign(url) { navigation = url; } } },
  setTimeout, clearTimeout, console,
};

vm.runInNewContext(fs.readFileSync("src/onigiri/web/static/app.js", "utf8"), context);
callbacks.forEach((callback) => callback());

(async () => {
  const event = { preventDefault() {} };
  const first = form.submit(event);
  await form.submit(event);
  assert.equal(requests.length, 1, "pending create is submitted only once");
  assert.equal(button.disabled, true);
  assert.equal(status.textContent, "Saving…");

  finishRequest({ ok: true, status: 201, json: async () => ({ revision: 1 }) });
  await first;
  assert.match(status.textContent, /create result is unknown/i);
  assert.match(status.textContent, /Check View items/);
  assert.equal(button.textContent, "Retry creation");
  assert.equal(button.disabled, false);
  assert.equal(fields.get("body"), "Unsent details", "draft survives the uncertain response");
  assert.equal(navigation, undefined, "an unconfirmed response must not navigate");
  assert.equal(requests.length, 1, "an uncertain response must not auto-retry");

  const retry = form.submit(event);
  assert.equal(requests.length, 2, "a second submit is an explicit retry");
  finishRequest({ ok: true, status: 201, json: async () => ({ key: "DRAFT" }) });
  await retry;
  assert.equal(navigation, "/item/DRAFT");
  assert.equal(JSON.parse(requests[1].options.body).body, "Unsent details");
  console.log("item create ambiguity, draft retention, and in-flight guard: passed");
})().catch((error) => { console.error(error); process.exitCode = 1; });

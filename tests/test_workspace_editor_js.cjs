// Run with node tests/test_workspace_editor_js.cjs; no browser dependencies.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const requests = [];
let navigation;
const context = {
  document: { addEventListener() {} },
  window: { location: { assign(url) { navigation = url; } } },
  FormData: class { constructor(form) { this.form = form; } get(name) { return this.form.fields.get(name); } },
  fetch(url, options) {
    return new Promise((resolve, reject) => requests.push({url, options, resolve, reject}));
  },
  setTimeout, clearTimeout, console,
};
vm.runInNewContext(fs.readFileSync("src/onigiri/web/static/app.js", "utf8"), context);

function makeForm() {
  const fields = new Map([
    ["title", "Original"], ["body", "Stored"], ["status", "backlog"],
    ["priority", "2"], ["due", ""],
  ]);
  const button = {disabled: false};
  const status = {hidden: true, textContent: ""};
  const listeners = {};
  return {
    fields, button, status, listeners, valid: true,
    dataset: {mode: "edit", key: "ONI-3", revision: "4"},
    querySelector(selector) { return selector === 'button[type="submit"]' ? button : status; },
    addEventListener(name, callback) { (listeners[name] ??= []).push(callback); },
    reportValidity() { return this.valid; },
    edit(name, value) { fields.set(name, value); for (const listener of listeners.input || []) listener(); },
  };
}
const ok = (key = "ONI-3", revision = 5) => ({ok: true, status: 200, json: async () => ({key, revision})});

(async () => {
  assert.equal(typeof context.window.OnigiriItemEditor?.init, "function", "dynamic editors have a public initializer");
  const form = makeForm();
  const changes = [], saved = [];
  const editor = context.window.OnigiriItemEditor.init(form, {onDirty: dirty => changes.push(dirty), onSaved: item => saved.push(item)});
  assert.equal(context.window.OnigiriItemEditor.init(form), editor, "initialization is idempotent");
  assert.equal(form.listeners.submit.length, 1);
  assert.equal(editor.isDirty(), false);
  form.edit("body", "Draft");
  assert.equal(editor.isDirty(), true);
  assert.deepEqual(changes, [true]);
  form.edit("body", "Stored");
  assert.equal(editor.isDirty(), false);
  form.edit("body", "Draft");
  const write = editor.save();
  assert.equal(editor.isPending(), true);
  assert.equal(editor.save(), write, "navigation and repeated submit share the same write");
  assert.equal(requests.length, 1);
  assert.equal(form.button.disabled, true);
  requests[0].resolve({ok: false, status: 409, json: async () => ({error: "Revision changed"})});
  assert.equal(await write, false);
  assert.equal(editor.isPending(), false);
  assert.equal(editor.isDirty(), true);
  assert.match(form.status.textContent, /Revision changed.*draft is still here/);
  assert.equal(form.fields.get("body"), "Draft");
  assert.equal(saved.length, 0);
  assert.equal(navigation, undefined);

  for (const response of [null, {ok: true, status: 200, json: async () => ({key: "ONI-3"})}, ok("OTHER-3")]) {
    const retry = editor.save();
    if (response) requests.at(-1).resolve(response); else requests.at(-1).reject(new Error("offline"));
    assert.equal(await retry, false);
    assert.equal(editor.isDirty(), true);
    assert.match(form.status.textContent, /result is unknown/);
  }
  const count = requests.length;
  await Promise.resolve();
  assert.equal(requests.length, count, "uncertain writes never retry automatically");
  const success = editor.save();
  requests.at(-1).resolve(ok());
  assert.equal(await success, true);
  assert.equal(editor.isDirty(), false);
  assert.equal(editor.isPending(), false);
  assert.equal(form.dataset.revision, "5");
  assert.equal(saved.length, 1);
  assert.equal(navigation, undefined, "pane callbacks replace full-page navigation");

  form.edit("body", "Submitted");
  const inFlight = editor.save();
  form.edit("body", "Newer unsent draft");
  requests.at(-1).resolve(ok("ONI-3", 6));
  assert.equal(await inFlight, false, "navigation must retain edits made during a save");
  assert.equal(form.dataset.revision, "6");
  assert.equal(editor.isDirty(), true);
  assert.equal(saved.length, 1, "newer draft is not replaced by a success callback");

  form.valid = false;
  assert.equal(await editor.save(), false);
  assert.equal(requests.length, count + 2, "public save respects form validation");
  const fullPage = makeForm();
  const fullEditor = context.window.OnigiriItemEditor.init(fullPage);
  fullPage.edit("title", "Full page draft");
  const fullSave = fullEditor.save();
  requests.at(-1).resolve(ok());
  assert.equal(await fullSave, true);
  assert.equal(navigation, "/item/ONI-3", "full page retains its default redirect");

  const refreshing = makeForm();
  const refreshedEditor = context.window.OnigiriItemEditor.init(refreshing);
  let finishRefresh;
  context.window.OnigiriItemEditor.init(refreshing, {
    onSaved() { return new Promise(resolve => { finishRefresh = resolve; }); },
  });
  refreshing.edit("body", "Saved before refresh");
  const refreshSave = refreshedEditor.save();
  requests.at(-1).resolve(ok());
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(typeof finishRefresh, "function", "callbacks can attach after full-page initialization");
  refreshing.edit("body", "Typed while refreshing");
  finishRefresh();
  assert.equal(await refreshSave, false, "navigation cannot discard edits typed during async refresh");
  assert.equal(refreshedEditor.isDirty(), true);
  console.log("workspace editor dirty state, refusal, uncertain saves, idempotence, and concurrent edits: passed");
})().catch(error => { console.error(error); process.exitCode = 1; });

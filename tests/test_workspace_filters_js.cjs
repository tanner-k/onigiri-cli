// The project filter floats as one roomy panel: it reopens after a filter
// change reloads the page, and closes with Close, Escape, or an outside click.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function element(extra = {}) {
  return {
    hidden: false, listeners: {},
    focus() { context.document.activeElement = this; },
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); },
    ...extra,
  };
}

function page({savedFocus = null, rememberedOpen = false} = {}) {
  const summary = element();
  const close = element({hidden: true});
  const control = element({name: "project", value: "ONI"});
  const outside = element();
  const panel = element({
    open: false,
    contains(node) { return [summary, close, control].includes(node); },
    querySelector(selector) { return ({summary, ".filter-close": close})[selector] || null; },
  });
  const saved = savedFocus ? {"onigiri-filter-focus": JSON.stringify(savedFocus)} : {};
  const ready = [];
  const handlers = {};
  global.context = {
    location: {pathname: "/board"},
    window: {matchMedia() { return {matches: false}; }},
    localStorage: {getItem() { return rememberedOpen ? "false" : null; }, setItem() {}},
    sessionStorage: {
      getItem(key) { return saved[key] ?? null; },
      setItem(key, value) { saved[key] = value; },
      removeItem(key) { delete saved[key]; },
    },
    document: {
      activeElement: outside,
      addEventListener(name, fn) { (name === "DOMContentLoaded" ? ready : (handlers[name] ||= [])).push(fn); },
      querySelector(selector) { return selector === ".project-filters" ? panel : null; },
      querySelectorAll(selector) { return selector === ".auto-filter input[type=checkbox]" ? [control] : []; },
      getElementById() { return null; },
    },
  };
  vm.runInNewContext(fs.readFileSync("src/onigiri/web/static/app.js", "utf8"), context);
  ready.find((fn) => String(fn).includes(".project-filters"))();
  const fire = (name, event) => (handlers[name] || []).forEach((fn) => fn(event));
  return {panel, summary, close, control, outside, fire};
}

// A fresh page keeps the floating panel closed, even with an old "keep open" preference.
let view = page({rememberedOpen: true});
assert.equal(view.panel.open, false);
assert.equal(view.close.hidden, false, "Close is offered once JavaScript runs");

// After a filter change navigates, the panel is open again on the control just toggled.
view = page({savedFocus: {path: "/board", name: "project", value: "ONI"}});
assert.equal(view.panel.open, true);
assert.equal(context.document.activeElement, view.control);

// Close returns focus to the toggle.
view.close.listeners.click[0]();
assert.equal(view.panel.open, false);
assert.equal(context.document.activeElement, view.summary);

// Escape closes it; focus moves back only when it was inside the panel.
view.panel.open = true;
view.control.focus();
view.fire("keydown", {key: "Escape"});
assert.equal(view.panel.open, false);
assert.equal(context.document.activeElement, view.summary);
view.panel.open = true;
view.outside.focus();
view.fire("keydown", {key: "Escape"});
assert.equal(view.panel.open, false);
assert.equal(context.document.activeElement, view.outside);

// Clicks inside keep it open; a click elsewhere closes it.
view.panel.open = true;
view.fire("click", {target: view.control});
assert.equal(view.panel.open, true);
view.fire("click", {target: view.outside});
assert.equal(view.panel.open, false);

console.log("floating project filter panel: passed");

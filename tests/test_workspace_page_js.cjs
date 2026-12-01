// Dynamic center refresh must restore interactions exactly once per element.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const sortable = [];
let reducedMotion = false;
const context = {
  document: {addEventListener() {}}, window: {matchMedia(query) {
    assert.equal(query, "(prefers-reduced-motion: reduce)");
    return {matches: reducedMotion};
  }},
  Sortable: {create(column, options) { sortable.push({column, options}); }},
  localStorage: {getItem() {return null;}, setItem() {}},
};
vm.runInNewContext(fs.readFileSync("src/onigiri/web/static/app.js", "utf8"), context);
assert.equal(typeof context.window.OnigiriPage?.init, "function");
function root() {
  const column = {};
  const board = {dataset: {dragGroup: "scope"}, querySelectorAll() {return [column];}};
  const lane = {dataset: {epic: "ONI-1"}, handlers: [], addEventListener(name, fn) {this.handlers.push(fn);}};
  const branch = {open: false};
  const button = {dataset: {expand: "true"}, handlers: [], addEventListener(name, fn) {this.handlers.push(fn);}};
  const actions = {hidden: true, querySelectorAll() {return [button];}};
  return {
    column, lane, branch, button, actions,
    querySelectorAll(selector) {return ({".board": [board], ".epic-lane": [lane], ".hierarchy-branch": [branch]})[selector] || [];},
    querySelector(selector) {return selector === ".hierarchy-actions" ? actions : null;},
  };
}
const original = root();
context.window.OnigiriPage.init(original);
context.window.OnigiriPage.init(original);
assert.equal(sortable.length, 1);
assert.equal(sortable[0].options.animation, 150);
assert.equal(original.lane.handlers.length, 1);
assert.equal(original.button.handlers.length, 1);
assert.equal(original.actions.hidden, false);
original.button.handlers[0]();
assert.equal(original.branch.open, true);
reducedMotion = true;
const replaced = root();
context.window.OnigiriPage.init(replaced);
assert.equal(sortable.length, 2);
assert.equal(sortable[1].options.animation, 0);
assert.equal(replaced.lane.handlers.length, 1);
console.log("dynamic center board, disclosure, and hierarchy initialization: passed");

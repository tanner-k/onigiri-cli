// Chart plots survive center replacement without retaining old theme listeners/views.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const embeds = [], themes = [];
let charts = [], color = "light";
const document = {
  documentElement: {}, addEventListener() {}, querySelector() {return null;},
  querySelectorAll(selector) {return selector === ".chart[data-chart]" ? charts : [];},
  getElementById(id) {return {textContent: JSON.stringify({name:id, value:charts[0].value})};},
};
const context = {
  document, window: {},
  getComputedStyle() {return {getPropertyValue() {return color;}};},
  matchMedia() {return {addEventListener(name, listener) {themes.push(listener);}};},
  vegaEmbed(container, spec, options) {
    return new Promise(resolve => embeds.push({container, spec, options, resolve}));
  },
};
vm.runInNewContext(fs.readFileSync("src/onigiri/web/static/app.js", "utf8"), context);
const init = context.window.OnigiriPage.init;
const view = () => ({finalized:0, finalize() {this.finalized++;}});
const tick = () => new Promise(resolve => setImmediate(resolve));

(async () => {
  const original = {dataset:{chart:"status"}, isConnected:true, value:1};
  charts = [original];
  init(document);
  assert.equal(embeds.length, 1, "the reusable initializer renders charts");
  const oldView = view(); embeds[0].resolve({view:oldView}); await tick();
  init(document);
  assert.equal(embeds.length, 1, "initializing the same DOM is idempotent");

  original.isConnected = false;
  const replacement = {dataset:{chart:"status"}, isConnected:true, value:2};
  charts = [replacement];
  init(document);
  assert.equal(embeds.length, 2, "new center nodes render updated chart data");
  assert.equal(embeds[1].spec.value, 2);
  assert.equal(oldView.finalized, 1, "replaced chart views release their resources");
  assert.equal(themes.length, 1, "replacement does not accumulate media listeners");
  const replacementView = view(); embeds[1].resolve({view:replacementView}); await tick();
  color = "dark"; themes[0]();
  assert.equal(embeds.length, 3);
  assert.equal(embeds[2].container, replacement, "theme changes render only current nodes");
  assert.equal(embeds[2].options.config.title.color, "dark");
  assert.equal(replacementView.finalized, 1);

  replacement.isConnected = false; charts = [];
  init(document);
  const lateView = view(); embeds[2].resolve({view:lateView}); await tick();
  assert.equal(lateView.finalized, 1, "late renders of removed nodes are finalized");
  console.log("dynamic Charts initialization, fresh data, theme changes, and view cleanup: passed");
})().catch(error => {console.error(error); process.exitCode = 1;});

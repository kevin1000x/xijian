/* Exercise the page handlers without a provider, browser or CSV download. */
"use strict";
const assert = require("node:assert/strict"), fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const nodes = new Map(), requests = [];
function node(tag) {
  return {tag, children: [], handlers: {}, dataset: {}, value: "", classList: {toggle() {}},
    addEventListener(type, fn) { this.handlers[type] = fn; },
    replaceChildren(...children) { this.children = children; },
    append(...children) { this.children.push(...children); },
    click() {}, setAttribute() {}, removeAttribute() {}, querySelectorAll() { return []; }};
}
function $(id) {
  if (!nodes.has(id)) nodes.set(id, node(id));
  return nodes.get(id);
}
const diff = {
  columns: [{key:"key0", label:"地区", type:"string"},
    {key:"delta0", metric:0, type:"integer", label:"变化额 · 金额"},
    {key:"delta1", metric:1, type:"integer", label:"变化额 · 件数"}],
  rows: [{key0:"A", delta0:"1152921504606846976", delta1:-5}, {key0:"B", delta0:null, delta1:8},
    {key0:"C", delta0:"1152921504606846977", delta1:2}, {key0:"D", delta0:-1, delta1:0}],
  metrics: ["金额", "件数"],
  row_groups: [{up:[0,2], down:[3], missing:[1]}, {up:[1,2], down:[0], same:[3]}],
  row_orders: [{absolute:[2,0,3,1], asc:[3,0,2,1], desc:[2,0,3,1]},
    {absolute:[1,0,2,3], asc:[0,3,2,1], desc:[1,2,3,0]}],
  choices: [{id:"old", name:"原表", created_at:"1"}], previous_run_id:"old",
};
const context = {
  document: {getElementById:$, createElement:node, querySelector:$, querySelectorAll:()=>[], body:node("body")},
  window: {setTimeout(){}, clearTimeout(){}}, console, AbortController, URLSearchParams,
  Option: function(text, value) { return {textContent:text, value}; },
  URL: {createObjectURL:()=>"blob:test"}, setTimeout() {},
  fetch: async (url, options) => {
    if (url.startsWith("/api/compare")) requests.push({url, body:JSON.parse(options.body)});
    return {ok:true, json:async()=>url==="/api/compare" ? diff : {}, blob:async()=>({})};
  }
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../workbench/app.js"), "utf8"), context);
const regions = () => $("compare-table").children[0].children[1].children.map(row => row.children[0].textContent);
function change(id, value) {
  $(id).value = value;
  $(id).handlers.change({target:$(id)});
}
(async () => {
  await new Promise(resolve => setImmediate(resolve));
  context.resetComparison({source:"local_deterministic", run_id:"new"}, true);
  await context.loadComparison();
  assert.deepEqual(regions(), ["A", "B", "C", "D"]);
  change("compare-sort", "absolute");
  assert.deepEqual(regions(), ["C", "A", "D", "B"]);
  $("compare-filters").children.find(button=>button.dataset.group==="up").handlers.click();
  assert.deepEqual(regions(), ["C", "A"]);
  change("compare-sort", "asc");
  assert.deepEqual(regions(), ["A", "C"]);
  assert.equal(requests.length, 1, "changing order or filter must not reload the comparison");
  await $("compare-export-view").handlers.click();
  assert.deepEqual(requests.at(-1).body.view, {metric:0, group:"up", sort:"asc"});
  change("compare-metric", "1");
  assert.deepEqual(regions(), ["A", "D", "C", "B"]);
  await $("compare-export-view").handlers.click();
  assert.deepEqual(requests.at(-1).body.view, {metric:1, group:"all", sort:"asc"});
  await $("compare-export").handlers.click();
  assert.deepEqual(requests.at(-1).body, {run_id:"new", previous_run_id:"old"});
  change("compare-sort", "original");
  assert.deepEqual(regions(), ["A", "B", "C", "D"]);
  diff.metrics = ["金额"];
  $("compare-metric").value = "0";
  await context.loadComparison();
  assert.equal($("compare-export-view").hidden, true);
  change("compare-sort", "desc");
  assert.equal($("compare-export-view").hidden, false);
  context.resetComparison({source:"local_deterministic", run_id:"again"}, true);
  assert.equal($("compare-sort-label").hidden, true);
  assert.equal($("compare-sort").value, "original");
  console.log("GUI comparison ordering and selected/export-all requests passed");
})().catch(error=>{console.error(error);process.exitCode=1;});

/* Exercise the page handlers without a provider, browser or CSV download. */
"use strict";
const assert = require("node:assert/strict"), fs = require("node:fs"), vm = require("node:vm"), path = require("node:path");
const nodes = new Map(), requests = [];
function node(tag) {
  return {tag, children: [], handlers: {}, dataset: {}, value: "", classList: {toggle() {}},
    addEventListener(type, fn) { this.handlers[type] = fn; },
    replaceChildren(...children) { this.children = children; },
    append(...children) { this.children.push(...children); },
    click() {}, focus() {}, setAttribute() {}, removeAttribute() {}, querySelectorAll() { return []; }};
}
function $(id) {
  if (!nodes.has(id)) nodes.set(id, node(id));
  return nodes.get(id);
}
const diff = {
  columns: [{key:"key0", label:"地区", type:"string"},
    {key:"key1", label:"片区", type:"string"},
    {key:"delta0", metric:0, type:"integer", label:"变化额 · 金额"},
    {key:"delta1", metric:1, type:"integer", label:"变化额 · 件数"}],
  rows: [{key0:"A", delta0:"1152921504606846976", delta1:-5}, {key0:"B", delta0:null, delta1:8},
    {key0:"C", delta0:"1152921504606846977", delta1:2}, {key0:"D", delta0:-1, delta1:0}],
  key_search_text: [["A","北.区"], ["B","北区"], ["C","北.区"], ["D","南区"]],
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
function search(value) {
  $("compare-query").value = value;
  $("compare-query").handlers.input();
}
(async () => {
  await new Promise(resolve => setImmediate(resolve));
  context.resetComparison({source:"local_deterministic", run_id:"new"}, true);
  await context.loadComparison();
  assert.deepEqual(regions(), ["A", "B", "C", "D"]);
  assert.equal($("compare-previous-search").hidden, true, "a single baseline needs no search");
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
  assert.equal($("compare-search").hidden, false);
  const beforeSearch = requests.length;
  for (const query of ["a", "A北", "1152921504606846977"]) {
    search(query);
    assert.match($("compare-count").textContent, /没有匹配/);
    assert.equal($("compare-table").hidden, true);
    assert.equal($("compare-export-view").hidden, true);
    assert.equal($("compare-export").hidden, false);
  }
  search("  .区  ");
  assert.deepEqual(regions(), ["A", "C"]);
  assert.match($("compare-count").textContent, /匹配 2/);
  $("compare-filters").children.find(button=>button.dataset.group==="up").handlers.click();
  assert.deepEqual(regions(), ["C"]);
  assert.match($("compare-count").textContent, /匹配 1/);
  change("compare-metric", "0");
  change("compare-sort", "desc");
  assert.deepEqual(regions(), ["C", "A"]);
  assert.equal(requests.length, beforeSearch, "group search must stay local");
  await $("compare-export-view").handlers.click();
  assert.deepEqual(requests.at(-1).body.view, {metric:0, group:"all", sort:"desc", query:".区"});
  await $("compare-export").handlers.click();
  assert.deepEqual(requests.at(-1).body, {run_id:"new", previous_run_id:"old"});
  $("compare-clear").handlers.click();
  assert.equal($("compare-query").value, "");
  assert.deepEqual(regions(), ["C", "A", "D", "B"]);
  search("   ");
  await $("compare-export-view").handlers.click();
  assert.deepEqual(requests.at(-1).body.view, {metric:0, group:"all", sort:"desc"});
  search("北");
  change("compare-previous", "other");
  assert.equal($("compare-query").value, "");
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(regions(), ["A", "B", "C", "D"]);
  diff.metrics = ["金额"];
  $("compare-metric").value = "0";
  await context.loadComparison();
  assert.equal($("compare-export-view").hidden, true);
  search("A");
  assert.equal($("compare-export-view").hidden, false, "a query alone permits a filtered export");
  $("compare-key-list").handlers.change();
  assert.equal($("compare-query").value, "");
  assert.equal($("compare-search").hidden, true);
  assert.equal($("compare-count").textContent, "");
  await context.loadComparison();
  change("compare-sort", "desc");
  assert.equal($("compare-export-view").hidden, false);
  search("北");
  context.resetComparison({source:"local_deterministic", run_id:"again"}, true);
  assert.equal($("compare-query").value, "");
  assert.equal($("compare-sort-label").hidden, true);
  assert.equal($("compare-sort").value, "original");
  diff.key_search_text = [];
  await context.loadComparison();
  assert.equal($("compare-search").hidden, true, "no alignment keys");
  diff.key_search_text = [["A"]];
  diff.rows = diff.rows.slice(0, 1);
  await context.loadComparison();
  assert.equal($("compare-search").hidden, true, "a single result needs no search");
  assert.equal($("compare-pages").hidden, true);
  console.log("GUI comparison ordering and selected/export-all requests passed");
  await testLargeTable();
  await testBaselineSearch();
  await testDifferingLabels();
})().catch(error=>{console.error(error);process.exitCode=1;});

async function testDifferingLabels() {
  vm.runInContext(`
    state.result = {run_id:"new", columns:[
      {key:"city", label:"地区"}, {key:"branch", label:"地区"}, {key:"m", label:"金额"}]};
    state.agentTask = {record:{result:state.result, version_kind:"reuse", proposal_id:"child", parent_id:"parent"}};
    resetComparison(state.result, true);
  `, context);
  delete diff.choices;
  delete diff.needs_previous;
  diff.needs_keys = diff.different_labels = true;
  diff.key_labels = ["地区（city）", "地区（branch）", "金额"];
  await context.loadComparison();
  const total = $("compare-total");
  assert.equal(total.hidden, false);
  assert.match($("compare-note").textContent, /文本.*不同/);
  assert.equal($("compare-export").hidden, true);
  assert.notEqual($("compare-key-list").children[0].children[1], $("compare-key-list").children[1].children[1]);
  delete diff.needs_keys;
  $("compare-total").handlers.click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.match($("compare-note").textContent, /单行汇总/);
  await $("compare-export").handlers.click();
  assert.equal(requests.at(-1).body.as_total, true);
  $("compare-key-list").handlers.change();
  assert.equal($("compare-export").hidden, true);
  $("compare-key-list").querySelectorAll = () => [{value:"city"}];
  $("compare-apply").handlers.click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(requests.at(-1).body.key_columns, ["city"]);
  assert.ok(!requests.at(-1).body.as_total);
  context.resetComparison({source:"local_deterministic", run_id:"next"}, true);
  assert.equal(total.hidden, true);
}

async function testBaselineSearch() {
  diff.choices = [
    {id:"recent", name:"本地月报", created_at:"2026-05-31"},
    {id:"earlier", name:"Q1 Archive", created_at:"2026-03-31"},
    {id:"other", name:"其他报表", created_at:"2026-02-28"},
  ];
  diff.previous_run_id = "recent";
  context.resetComparison({source:"local_deterministic", run_id:"current"}, true);
  await context.loadComparison();
  const select = $("compare-previous"), query = $("compare-previous-query");
  const options = () => select.children.map(item => item.value);
  function filter(text) {
    query.value = text;
    query.handlers.input();
  }
  assert.equal($("compare-previous-search").hidden, false);
  search("东");
  $("compare-next").handlers.click();
  const initialRows = regions(), before = requests.length;
  filter(" aRchiVe ");
  assert.deepEqual(options(), ["recent", "earlier"]);
  assert.equal(select.value, "recent");
  assert.match($("compare-previous-count").textContent, /匹配 1.*当前/);
  filter("2026-02");
  assert.deepEqual(options(), ["recent", "other"]);
  filter("recent");
  assert.deepEqual(options(), ["recent"], "matching excludes the internal ID");
  assert.match($("compare-previous-count").textContent, /没有匹配.*当前/);
  assert.equal(requests.length, before);
  assert.deepEqual(regions(), initialRows, "filtering baselines preserves the current table page");
  await $("compare-export-view").handlers.click();
  assert.deepEqual(requests.at(-1).body, {run_id:"current", previous_run_id:"recent",
    view:{metric:0, group:"all", sort:"original", query:"东"}});
  $("compare-previous-clear").handlers.click();
  assert.equal(query.value, "");
  assert.equal(select.value, "recent");
  assert.deepEqual(options(), ["recent", "earlier", "other"]);
  assert.equal(requests.length, before + 1);

  filter("2026-03");
  diff.previous_run_id = "earlier";
  change("compare-previous", "earlier");
  filter("其他");
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(requests.at(-1).body, {run_id:"current", previous_run_id:"earlier"});
  assert.equal(requests.length, before + 2);
  assert.equal(query.value, "其他", "a pending comparison cannot overwrite a new query");
  assert.equal(select.value, "earlier");
  assert.deepEqual(options(), ["earlier", "other"]);
  assert.equal($("compare-query").value, "");

  diff.needs_previous = "类型不一致";
  await context.loadComparison();
  filter("月报");
  assert.deepEqual(options(), ["earlier", "recent"], "another baseline remains available after an error");
  assert.equal($("compare-export").hidden, true);
  context.resetComparison({source:"local_deterministic", run_id:"newer"}, true);
  assert.equal(query.value, "");
  assert.equal($("compare-previous-search").hidden, true);
  assert.equal($("compare-previous-count").textContent, "");
  assert.deepEqual(options(), []);
  console.log("GUI baseline name/date filters, stable selection, pending loads and resets passed");
}

async function testLargeTable() {
  const indices = Array.from({length:213}, (_, i) => i);
  diff.columns[0].type = "number";
  diff.rows = indices.map(i => ({key0:i, key1:i<205?"东":"西", delta0:i-3}));
  diff.key_search_text = diff.rows.map(row => [row.key0 + ".0", row.key1]);
  diff.row_orders = [{asc:indices, desc:[...indices].reverse()}];
  diff.row_groups = [{up:indices.slice(4), same:[3], down:[0,1,2]}];
  await context.loadComparison();
  const beforePaging = requests.length;
  assert.equal(regions().length, 100);
  assert.equal(regions()[1], "1.0", "show the exact key text used for search");
  assert.equal($("compare-pages").hidden, false);
  assert.equal($("compare-prev").hidden, true);
  assert.equal($("compare-next").hidden, false);
  $("compare-table").scrollTop = 250;
  $("compare-next").handlers.click();
  assert.equal($("compare-table").scrollTop, 0);
  assert.equal(regions()[0], "100.0");
  assert.match($("compare-page-count").textContent, /2.*3.*213/);
  $("compare-next").handlers.click();
  assert.equal(regions().length, 13);
  assert.equal($("compare-next").hidden, true);
  $("compare-prev").handlers.click();
  assert.equal(regions()[0], "100.0");
  search("东");
  assert.equal(regions()[0], "0.0");
  $("compare-next").handlers.click();
  change("compare-sort", "desc");
  assert.equal(regions()[0], "204.0");
  $("compare-next").handlers.click();
  $("compare-filters").children.find(button=>button.dataset.group==="up").handlers.click();
  assert.match($("compare-count").textContent, /匹配 201/);
  assert.equal(regions()[0], "204.0");
  $("compare-next").handlers.click();
  $("compare-next").handlers.click();
  assert.deepEqual(regions(), ["4.0"]);
  assert.equal(requests.length, beforePaging);
  await $("compare-export-view").handlers.click();
  assert.deepEqual(requests.at(-1).body.view, {metric:0, group:"up", sort:"desc", query:"东"});
  search("西");
  assert.equal($("compare-pages").hidden, true);
  assert.equal(regions().length, 8);
  search("1.0");
  assert(regions().includes("11.0"));
  assert(!regions().includes("1.0"), "the change type still applies to search");
  $("compare-clear").handlers.click();
  $("compare-next").handlers.click();
  change("compare-metric", "0");
  assert.equal($("compare-prev").hidden, true);
  assert.equal(regions()[0], "212.0");
  search("找不到");
  assert.equal($("compare-pages").hidden, true);
  assert.equal($("compare-table").children.length, 0);
  console.log("GUI comparison key text, search, bounded pages and full filtered exports passed");
}

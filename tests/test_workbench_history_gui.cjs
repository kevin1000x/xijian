/* Run with Node. Exercise the actual page handlers with local HTTP responses. */
"use strict";
const assert=require("node:assert/strict"),fs=require("node:fs"),vm=require("node:vm"),path=require("node:path");
const source=fs.readFileSync(path.join(__dirname,"../workbench/app.js"),"utf8");
const nodes=new Map(), requests=[];
function node(tag){
  return {tag,children:[],handlers:{},value:"",textContent:"",disabled:false,hidden:false,
    classList:{toggle(){}},dataset:{},style:{},append(...items){this.children.push(...items);},
    replaceChildren(...items){this.children=items;},addEventListener(k,fn){this.handlers[k]=fn;},
    querySelectorAll(){return [];},setAttribute(){},removeAttribute(){},focus(){},scrollIntoView(){}};
}
const $=id=>{if(!nodes.has(id))nodes.set(id,node(id));return nodes.get(id);};
const content=n=>[n.textContent,...n.children.map(content)].join(" ");
const click=n=>n.handlers.click();
const item={proposal_id:"abc12345-old",status:"EXECUTED_UNVERIFIED",alias:"",updated_at:"2026-12-02T03:04:05",reusable:true};
const history=(page=1)=>({tasks:[item],statuses:[item.status],total:21,page,page_size:20,unreadable:1});
const record={proposal_id:item.proposal_id,status:item.status,candidate_sha256:"pin",result:{status:item.status,run_id:"old-run"}};
const runs=Array.from({length:35},(_,i)=>({id:"local-"+i,name:(i===34?"Archive":"Run")+" "+i,
  created_at:"2026-01-02 12:34:56",status:"EXECUTED_UNVERIFIED"}));
const plans=Array.from({length:105},(_,i)=>({id:"plan-"+i,name:(i===104?"Archive":"Plan")+" "+i,
  spec:{version:1,metrics:[{id:"m1",op:"count",label:"Count "+i}]}}));
let respond=(url,body)=>{
  if(url.pathname==="/api/bootstrap")return {runs:runs.slice(0,30),plans:plans.slice(0,100)};
  if(["/api/runs","/api/plans"].includes(url.pathname)){
    const page=Number(url.searchParams.get("page")),q=url.searchParams.get("q");
    const matches=(url.pathname==="/api/runs"?runs:plans).filter(r=>r.name.includes(q));
    return {items:matches.slice(10*(page-1),10*page),page,page_size:10,total:matches.length};
  }
  if(url.pathname==="/api/runs/local-34")return {status:"EXECUTED_UNVERIFIED",
    correctness:"NOT_EVALUATED",source:"local_deterministic",run_id:"local-34",columns:[],rows:[]};
  if(url.pathname==="/api/agent/history")return history(Number(url.searchParams.get("page")));
  if(url.pathname==="/api/agent/tasks/"+item.proposal_id)return record;
  if(url.pathname==="/api/agent/alias")return {proposal_id:body.proposal_id,alias:item.alias=body.alias};
  return {};
};
const context={document:{getElementById:$,createElement:node,createTextNode:text=>({...node("text"),textContent:text}),
    querySelector:$,querySelectorAll:()=>[],body:node("body")},
  window:{setTimeout(){},clearTimeout(){},matchMedia(){return {matches:true};}},AbortController,URLSearchParams,console,
  fetch:async(path,options)=>{
    const url=new URL(path,"http://localhost"),body=options.body&&JSON.parse(options.body);
    requests.push({url,body});
    const value=await respond(url,body);
    return {ok:true,json:async()=>value};
  }};
vm.createContext(context);
vm.runInContext(source,context);
const state=vm.runInContext("state",context);
const turn=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
  await turn();
  assert(!requests.some(r=>["/api/runs","/api/plans"].includes(r.url.pathname)),
    "startup should only use bounded bootstrap data for both lists");
  const draft={version:1,metrics:[{id:"m2",op:"count",label:"Edited"}]};
  state.spec=draft;
  for(const kind of ["run","plan"]){
    const list=$(kind+"-list");
    assert.equal(list.children.length,10);
    if(kind==="run")assert.match(content(list),/2026-01-02 12:34/);
    await click($(kind+"-next"));
    assert.match(content(list.children[0]),/ 10/);
    await click($(kind+"-prev"));
    assert.match(content(list.children[0]),/ 0/);
    $(kind+"-query").value="Archive";
    await $(kind+"-filter").handlers.submit({preventDefault(){}});
    assert.equal(list.children.length,1);
    assert.match(content(list),/Archive/);
    assert.equal(state.spec,draft,"browsing doesn't change the editor");
    await click(list.children[0]);
    if(kind==="run"){
      assert.equal(state.result.run_id,"local-34");
      assert.equal(state.resultContext.historical,true);
      assert.equal(state.spec,draft,"reading a saved result preserves the current draft");
    }else assert.equal(state.spec.metrics[0].label,"Count 104","only explicit plan selection loads a definition");
    await click($(kind+"-clear"));
    assert.equal($(kind+"-query").value,"");
    assert.equal(list.children.length,10);
  }
  assert(!requests.some(r=>r.body),"list browsing never runs a saved analysis");
  console.log("GUI local lists: bounded startup, names, paging, draft preservation and plan selection passed");
  assert.match(content($("agent-task-list")),/2026-12-02.*abc12345.*复用/);
  assert.match(content($("history-warning")),/1.*无法读取/);
  const initial=requests.length;
  await context.pollAgent();
  assert.equal(requests.slice(initial).some(r=>r.url.pathname==="/api/agent/history"),false,
    "do not scan closed history on every poll");
  $("agent-history").open=true;
  $("history-query").value="old";
  $("history-status").value=item.status;
  await $("history-filter").handlers.submit({preventDefault(){}});
  await click($("history-next"));
  $("history-reusable").checked=true;
  await $("history-reusable").handlers.change({preventDefault(){}});
  assert.equal(requests.at(-1).url.searchParams.get("page"),"1","changing reuse filter resets pagination");
  await click($("history-next"));
  await turn();
  const row=$("agent-task-list").children[0];
  await click(row.children[1]);
  $("history-alias").value="季报 <img>";
  item.updated_at="2026-12-02T03:04:06";
  await context.pollAgent();
  const latest=requests.filter(r=>r.url.pathname==="/api/agent/history").pop();
  assert.equal(latest.url.searchParams.get("q"),"old");
  assert.equal(latest.url.searchParams.get("status"),item.status);
  assert.equal(latest.url.searchParams.get("reusable"),"1");
  assert.equal(latest.url.searchParams.get("page"),"2");
  assert.equal($("history-alias").value,"季报 <img>");
  assert.equal(requests.filter(r=>r.body).length,0);
  const normal=respond;
  let finishPoll;
  respond=(url,body)=>url.pathname==="/api/agent/history"?
    new Promise(resolve=>{finishPoll=resolve;}):normal(url,body);
  const latePoll=context.pollAgent();
  respond=normal;
  await click($("history-clear"));
  finishPoll({...history(2),tasks:[],total:0});
  await latePoll;
  assert.match(content($("history-count")),/1\/2/,"late polling cannot restore the old filter or page");
  assert.equal($("history-reusable").checked,false);
  assert.equal($("history-query").value,"");
  assert.equal($("history-status").value,"");
  assert.equal($("history-alias").value,"季报 <img>","clearing filters never discards an alias edit");
  const clear=requests.at(-1).url.searchParams;
  assert.equal(clear.get("q"),"");
  assert.equal(clear.get("status"),"");
  assert.equal(clear.get("reusable"),"0");
  assert.equal(clear.get("page"),"1");
  await $("history-alias-form").handlers.submit({preventDefault(){}});
  await turn();
  assert.deepEqual(requests.find(r=>r.body).body,{proposal_id:item.proposal_id,alias:"季报 <img>"});
  assert.match(content($("agent-task-list")),/季报 <img>/);
  context.renderResult=result=>{state.result=result;};
  await click($("agent-task-list").children[0].children[0]);
  assert.equal(state.agentTask.record.proposal_id,item.proposal_id);
  assert.equal(state.result.run_id,"old-run");
  assert.equal(requests.filter(r=>r.body).length,1,"opening a task never reruns it");
  console.log("GUI history: combined filters, clear, paging, alias edits during polling and opening old results passed");
  assert.equal($("agent-reuse").hidden,true,"review compatibility before confirming execution");
  state.dataset={name:"本次表",dataset_id:"new-data"};
  const original=respond;
  const report={proposal_id:item.proposal_id,dataset_id:"new-data",compatible:false,legacy:false,execution_authorized:true,
    fields:[{column:"金额",expected:"int64",actual:"float64",issue:"dtype_widening"},
      {column:"渠道",expected:"object",actual:"object",issue:"unknown_enum_value"},
      {column:"地区",expected:"object",actual:null,issue:"missing_declared_column"}],ignored_columns:["附注"]};
  respond=(url,body)=>url.pathname==="/api/agent/reuse-check"?report:original(url,body);
  await click($("agent-reuse-check"));
  assert.deepEqual(requests.at(-1).body,{proposal_id:item.proposal_id,dataset_id:"new-data"});
  assert.match(content($("reuse-report")),/金额.*int64.*float64.*拓宽.*渠道.*枚举.*地区.*缺失.*附注/);
  assert.equal($("agent-reuse").hidden,true);
  await click($("agent-reuse"));
  assert.equal(requests.filter(r=>r.url.pathname==="/api/agent/reuse").length,0);
  const success={...report,compatible:true,fields:[{column:"金额",expected:"int64",actual:"int64",issue:null}]};
  let release;
  respond=()=>new Promise(resolve=>{release=resolve;});
  const late=click($("agent-reuse-check"));
  state.dataset={dataset_id:"changed",name:"新表"};state.revision++;
  release(success);await late;
  assert.equal($("agent-reuse").hidden,true,"late response cannot authorize changed data");
  assert.doesNotMatch(content($("reuse-report")),/可以复用/);
  state.dataset={name:"本次表",dataset_id:"new-data"};
  respond=()=>({...success,execution_authorized:false});
  await click($("agent-reuse-check"));
  assert.equal($("agent-reuse").hidden,true,"a matching schema alone cannot grant execution");
  assert.match(content($("reuse-report")),/执行授权/);
  respond=()=>({...success,proposal_id:"other-task"});
  await click($("agent-reuse-check"));
  assert.equal($("agent-reuse").hidden,true);
  respond=(url,body)=>{
    if(url.pathname==="/api/agent/reuse-check")return success;
    if(url.pathname==="/api/agent/reuse")return {...record,proposal_id:"new-task",result:{...record.result,run_id:"new-run"}};
    return original(url,body);
  };
  await click($("agent-reuse-check"));
  assert.equal($("agent-reuse").hidden,false);
  state.dataset={dataset_id:"changed",name:"新表"};
  await click($("agent-reuse"));
  assert.equal(requests.filter(r=>r.url.pathname==="/api/agent/reuse").length,0);
  state.dataset={name:"本次表",dataset_id:"new-data"};
  await click($("agent-reuse-check"));
  await click($("agent-reuse"));
  assert.equal(requests.filter(r=>r.url.pathname==="/api/agent/reuse").length,1);
  assert.equal(state.agentTask.record.proposal_id,"new-task");
  assert.equal(state.result.run_id,"new-run");
  assert.equal($("agent-reuse").hidden,true);
  console.log("GUI reuse: field diagnostics, stale input and explicit execution passed");

  context.Option=function(text,value){return {...node("option"),textContent:text,value};};
  const diff={columns:[{key:"delta0",metric:0,type:"integer",label:"变化额 · 金额"},
    {key:"delta1",metric:1,type:"integer",label:"变化额 · 件数"}],
    rows:[{delta0:20,delta1:-5},{delta0:0,delta1:-8}],metrics:["金额","件数"],
    row_groups:[{changed:[0],up:[0],same:[1]},{changed:[0,1],down:[0,1]}]};
  const choices=[{name:"B",id:"b",created_at:"2"},{name:"A",id:"a",created_at:"1"}];
  respond=(url,body)=>body.previous_run_id==="a"?{...diff,choices,previous_run_id:"a"}:
    {choices,previous_run_id:"b",needs_previous:"类型不同。"};
  context.resetComparison({source:"local_deterministic",run_id:"c"},true);
  await context.loadComparison();
  assert.equal($("compare-previous-label").hidden,false);
  assert.equal($("compare-export").hidden,true);
  assert.match($("compare-note").textContent,/切换上期/);
  $("compare-previous").handlers.change({target:{value:"a"}});
  await turn();
  assert.equal($("compare-previous").value,"a");
  assert.match(content($("compare-table")),/\+20/);
  assert.equal($("compare-export").hidden,false);
  const filters=$("compare-filters");
  const earlier=requests.length;
  click(filters.children.find(button=>button.dataset.group==="same"));
  assert.doesNotMatch(content($("compare-table")),/\+20/);
  assert.equal($("compare-export-view").hidden,false);
  $("compare-metric").value="1";
  $("compare-metric").handlers.change();
  assert.match(content(filters),/减少 2/);
  assert.match(content($("compare-table")),/-5.*-8/);
  assert.equal(requests.length,earlier,"switching filters and metrics stays local");

  const reused={run_id:"new-run",columns:[{key:"city",label:"城市"},{key:"amount",label:"金额"}]};
  state.agentTask.record={version_kind:"reuse",result:reused,parent_id:"original",proposal_id:"child"};
  state.result=reused;
  context.resetComparison(reused,true);
  respond=(url,body)=>body.key_columns?.length?diff:{needs_keys:true};
  await context.loadComparison();
  assert.equal($("compare-keys").hidden,false);
  assert.equal($("compare-export").hidden,true);
  const list=$("compare-key-list");
  list.querySelectorAll=()=>[list.children[0].children[0]];
  click($("compare-apply"));
  await turn();
  assert.deepEqual(requests.at(-1).body,{run_id:"new-run",proposal_id:"child",
    previous_proposal_id:"original",key_columns:["city"]});
  assert.equal($("compare-export").hidden,false);
  list.handlers.change();
  assert.equal($("compare-export").hidden,true);
  assert.equal($("compare-export-view").hidden,true);
  assert.equal($("compare-toolbar").hidden,true);
  assert.equal($("compare-table").hidden,true);
  console.log("GUI comparison: alternate history, explicit Agent keys and stale export controls passed");

  await testPlanChecks(normal);
})().catch(error=>{console.error(error);process.exitCode=1;});

async function testPlanChecks(normal){
  const list=$("plan-list"),query=$("plan-query"),draft=state.spec,start=requests.length;
  query.value="尚未提交的查找";
  const table={dataset_id:"data-a",name:"今年",row_count:1,columns:[{name:"金额",type:"integer"}],
    preview:[{"金额":12345}]};
  const check=body=>({items:body.plan_ids.map(id=>id==="plan-1"?
    {id,compatible:false,code:"missing_column",message:"缺少列「地区 <img>」"}:
    {id,compatible:true,code:"compatible",message:""}).reverse()});
  respond=(url,body)=>{
    if(url.pathname==="/api/import")return table;
    if(url.pathname==="/api/plans/check")return check(body);
    return normal(url,body);
  };
  await click($("example-button"));
  await turn();
  assert.deepEqual(requests.slice(start).map(r=>r.url.pathname),["/api/import","/api/plans/check"]);
  assert.deepEqual(requests.at(-1).body,{dataset_id:"data-a",plan_ids:plans.slice(0,10).map(p=>p.id)});
  assert.match(content(list.children[0]),/字段匹配/);
  assert.match(content(list.children[1]),/需调整.*缺少列「地区 <img>」/);
  assert.equal(query.value,"尚未提交的查找");
  assert.equal(state.spec,draft);
  assert.equal(state.preview,null,"checking plans must not create a confirmation");

  const working=respond;
  let releaseOld;
  respond=(url,body)=>{
    if(url.pathname==="/api/import")return {...table,dataset_id:"data-b",name:"去年"};
    if(url.pathname==="/api/plans/check")return new Promise(resolve=>{
      releaseOld=()=>resolve({items:body.plan_ids.map(id=>({id,compatible:false,code:"missing",message:"过期的字段"}))});
    });
    return normal(url,body);
  };
  await click($("example-button"));
  assert.doesNotMatch(content(list),/字段匹配|需调整/,"old indicators disappear immediately on new input");
  respond=working;
  await click($("example-button"));
  releaseOld();
  await turn();
  assert.doesNotMatch(content(list),/过期的字段/);
  assert.match(content(list.children[0]),/字段匹配/);
  const revision=state.revision;
  await click($("plan-next"));
  await turn();
  assert.deepEqual(requests.at(-1).body,{dataset_id:"data-a",plan_ids:plans.slice(10,20).map(p=>p.id)});
  assert.equal(state.revision,revision);
  assert.equal(state.spec,draft);
  assert.equal(query.value,"尚未提交的查找");
  respond=(url,body)=>url.pathname==="/api/plans/check"?{items:[]}:working(url,body);
  await click($("plan-prev"));
  await turn();
  assert.match(content($("plan-check-status")),/无法检查/);
  assert.equal($("plan-check-retry").hidden,false);
  assert.equal(state.spec,draft);
  await click(list.children[1]);
  assert.equal(state.spec.metrics[0].label,"Count 1","failed check never blocks loading the plan");
  respond=(url,body)=>{
    if(url.pathname==="/api/plans/check")throw new Error("network unavailable");
    return working(url,body);
  };
  await click($("plan-check-retry"));
  assert.equal($("plan-check-retry").hidden,false);
  respond=working;
  await click($("plan-check-retry"));
  assert.equal($("plan-check-retry").hidden,true);
  assert.match(content(list.children[0]),/字段匹配/);
  assert.match(content(list.children[1]),/需调整.*缺少列/);
  assert.equal(state.spec.metrics[0].label,"Count 1");
  assert(!requests.slice(start).some(r=>["/api/preview","/api/run"].includes(r.url.pathname)));

  let finishPage;
  respond=(url,body)=>url.pathname==="/api/plans/check"?
    new Promise(resolve=>{finishPage=()=>resolve({items:[]});}):working(url,body);
  await click($("plan-next"));
  const beforeEmpty=requests.length;
  query.value="no matches";
  await $("plan-filter").handlers.submit({preventDefault(){}});
  finishPage();
  await turn();
  assert.match(content(list),/没有匹配/);
  assert.equal($("plan-check-status").textContent,"");
  assert.equal($("plan-check-retry").hidden,true);
  assert(!requests.slice(beforeEmpty).some(r=>r.url.pathname==="/api/plans/check"));

  respond=working;
  await click($("plan-clear"));
  await turn();
  query.value="未提交的检索词";
  const saved={id:"new-plan",name:"新方案",spec:state.spec};
  state.resultContext={dataset_id:table.dataset_id,revision:state.revision,spec:state.spec};
  $("plan-name").value=saved.name;
  respond=(url,body)=>url.pathname==="/api/plans"&&body?saved:working(url,body);
  $("save-form").handlers.submit({preventDefault(){}});
  await turn();
  assert.equal(query.value,"未提交的检索词","saving a new plan must preserve the draft search text");
  assert.match(content(list.children[0]),/新方案.*字段匹配/);
  assert.deepEqual(requests.at(-1).body,{dataset_id:"data-a",plan_ids:["new-plan",...plans.slice(0,9).map(p=>p.id)]});
  console.log("GUI plans: visible IDs only, field checks, retries, stale data, pagination and save passed");
}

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
let respond=(url,body)=>{
  if(url.pathname==="/api/agent/history")return history(Number(url.searchParams.get("page")));
  if(url.pathname==="/api/agent/tasks/"+item.proposal_id)return record;
  if(url.pathname==="/api/agent/alias")return {proposal_id:body.proposal_id,alias:item.alias=body.alias};
  return {};
};
const context={document:{getElementById:$,createElement:node,querySelector:$,querySelectorAll:()=>[],body:node("body")},
  window:{setTimeout(){},clearTimeout(){}},AbortController,URLSearchParams,console,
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
  await turn();
  const row=$("agent-task-list").children[0];
  await click(row.children[1]);
  $("history-alias").value="季报 <img>";
  item.updated_at="2026-12-02T03:04:06";
  await context.pollAgent();
  const latest=requests.filter(r=>r.url.pathname==="/api/agent/history").pop();
  assert.equal(latest.url.searchParams.get("q"),"old");
  assert.equal(latest.url.searchParams.get("status"),item.status);
  assert.equal(latest.url.searchParams.get("page"),"2");
  assert.equal($("history-alias").value,"季报 <img>");
  assert.equal(requests.filter(r=>r.body).length,0);
  await $("history-alias-form").handlers.submit({preventDefault(){}});
  await turn();
  assert.deepEqual(requests.find(r=>r.body).body,{proposal_id:item.proposal_id,alias:"季报 <img>"});
  assert.match(content($("agent-task-list")),/季报 <img>/);
  context.renderResult=result=>{state.result=result;};
  await click($("agent-task-list").children[0].children[0]);
  assert.equal(state.agentTask.record.proposal_id,item.proposal_id);
  assert.equal(state.result.run_id,"old-run");
  assert.equal(requests.filter(r=>r.body).length,1,"opening a task never reruns it");
  console.log("GUI history: search, paging, alias edits during polling and opening old results passed");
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
})().catch(error=>{console.error(error);process.exitCode=1;});

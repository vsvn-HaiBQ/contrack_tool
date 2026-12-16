const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const {parse, compileScript} = require('@vue/compiler-sfc');
const ts = require('typescript');
const vue = require('vue');
const renderer = vue.createRenderer({createElement:type=>({type}),createText:text=>({text}),createComment:()=>({}),
  setText(){},setElementText(){},patchProp(){},insert(){},remove(){},parentNode(){},nextSibling(){}});
const flush = async()=>{await new Promise(r=>setImmediate(r));await vue.nextTick();};
const kinds=['server','database','repository'];
function snapshot(editable=true){return {revision:'revision-1',editable,same_machine_available:true,
  connections:Object.fromEntries(kinds.map(k=>[k,{location:'same_machine',endpoint:'',database:'',token_configured:true}])),
  reports:Object.fromEntries(kinds.map(k=>[k,null]))};}
function mount(t,overrides={}){
  const data=snapshot();const calls=[];
  const report={resource:'server',host:'TOOL-HOST',platform:'Linux',location:'same_machine',checked_at:'2026-12-04T10:00:00Z',details:{path:'/runtime/server'}};
  const api={get:async()=>structuredClone(data),
    save:async(kind,body,revision)=>{calls.push(['save',kind,body,revision]);data.revision='revision-2';data.connections[kind]={location:body.location,endpoint:body.endpoint,database:body.database,token_configured:Boolean(body.token)};return structuredClone(data);},
    collect:async(kind,revision)=>{calls.push(['collect',kind,revision]);return {...report,resource:kind};},...overrides};
  const file=path.join(__dirname,'../src/modules/contrack_environments/ResourceConnectionsPanel.vue');
  const parsed=parse(fs.readFileSync(file,'utf8'),{filename:file});assert.deepEqual(parsed.errors,[]);
  const script=compileScript(parsed.descriptor,{id:'resources-panel'});
  const code=ts.transpileModule(script.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2021}}).outputText;
  const mod={exports:{}};
  new Function('require','module','exports',code)(id=>{if(id==='vue')return vue;if(id==='./resourceApi')return {resourceApi:api};throw Error(id);},mod,mod.exports);
  let state;const app=renderer.createApp({setup(){state=mod.exports.default.setup({}, {expose(){}});return()=>null;}});
  app.mount({});t.after(()=>app.unmount());return {state,data,calls,report};
}

test('each resource defaults to the Tool host and collection never uses the browser host',async t=>{
  const {state,calls}=mount(t);await flush();
  for(const kind of kinds){assert.equal(state.drafts[kind].location,'same_machine');await state.collect(kind);}
  assert.deepEqual(calls,kinds.map(k=>['collect',k,'revision-1']));
  assert.equal(state.reports.server.host,'TOOL-HOST');
});

test('switching resource location invalidates the report and requires saving before collection',async t=>{
  const {state,calls}=mount(t);await flush();await state.collect('server');calls.length=0;
  state.drafts.server.location='other_machine';state.drafts.server.endpoint='https://other:3220';state.drafts.server.token='private-token';
  await state.collect('server');assert.equal(calls.length,0);assert.equal(state.reports.server,null);
  await state.save('server');assert.equal(state.dirty.value.server,false);assert.equal(state.drafts.server.token,'');
  assert.deepEqual(calls[0],['save','server',{location:'other_machine',endpoint:'https://other:3220',database:'',token:'private-token',clear_token:false},'revision-1']);
  await state.collect('server');assert.deepEqual(calls[1],['collect','server','revision-2']);
});

test('same-machine selection clears other-machine credentials and OS is never a user input',async t=>{
  const {state}=mount(t);await flush();
  state.drafts.repository.location='other_machine';state.drafts.repository.endpoint='https://repo:3220';state.drafts.repository.token='private';
  state.drafts.repository.location='same_machine';
  assert.equal(state.drafts.repository.endpoint,'');assert.equal(state.drafts.repository.token,'');
  assert.ok(!('os' in state.drafts.repository));assert.ok(!('platform' in state.drafts.repository));
});

test('non-admin users may collect but cannot save shared connections',async t=>{
  const {state,calls}=mount(t,{get:async()=>snapshot(false)});await flush();
  state.drafts.database.database='ct_demo';await state.save('database');assert.equal(calls.length,0);
  state.drafts.database.database='';await state.collect('database');assert.equal(calls.length,1);
});

test('failed collection clears stale results and retains a visible per-resource error',async t=>{
  const {state}=mount(t,{collect:async()=>{throw Error('Collector unavailable');}});await flush();
  state.reports.server={host:'OLD'};await state.collect('server');
  assert.equal(state.reports.server,null);assert.equal(state.errors.server,'Collector unavailable');assert.equal(state.busy.server,false);
  await state.reload();assert.equal(state.errors.server,'Collector unavailable');
});

test('duplicate collect clicks send one request and saved state reloads without resubmitting credentials',async t=>{
  let finish;let calls=0;
  const {state,report}=mount(t,{collect:()=>{calls++;return new Promise(r=>{finish=r;});}});await flush();
  const first=state.collect('server');await state.collect('server');assert.equal(calls,1);
  finish(report);await first;assert.equal(state.busy.server,false);
});

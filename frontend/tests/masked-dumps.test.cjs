const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const { parse, compileScript, compileTemplate } = require('@vue/compiler-sfc');
const ts = require('typescript');
const vue = require('vue');
const renderer = vue.createRenderer({createElement:type=>({type}),createText:text=>({text}),createComment:()=>({}),
  setText(){},setElementText(){},patchProp(){},insert(){},remove(){},parentNode(){},nextSibling(){}});
const flush = async()=>{await new Promise(r=>setImmediate(r));await vue.nextTick();};
const id='20261224T010101-aaaaaaaaaaaa';
const scope={project_id:'p1',branch_uuid:'b1'};
function environment(){return {id,name:'Masked demo',filename:'customer.dump',bytes:1024,status:'PLANNED',database:'ct_md_demo',
  created_at:'2026-12-24T01:01:01Z',schema_version:'5.2.0',plan_job_id:id,
  inventory:{scopes:[{...scope,project_name:'Project 1',branch_name:'Main'},{project_id:'p1',branch_uuid:'b2',branch_name:'Other'}],repositories:[]},
  plan:{scopes:[scope],issues:[],warnings:['Synthetic content'],summary:{repositories:1,physical_files:1,file_records:1,timestamp_repairs:0},repositories:[],files:[],file_preview_limit:100}};}
function mount(t,overrides={}){
  const data={enabled:true,busy:false,configuration_error:null,host:{enabled:true},max_upload_bytes:1024**3,
    items:[],jobs:[],total:0,offset:0,limit:5,wars:[{id:'war520',name:'ConTrack 5.2.0',schema:'5.2.0'}]};
  const env=environment();const calls=[];
  const api={overview:async()=>structuredClone(data),environment:async()=>structuredClone(env),
    job:async()=>({run_id:id,environment_id:id,action:'plan',status:'SUCCESS',created_at:'2026-12-24T01:01:01Z'}),
    plan:async(...args)=>{calls.push(['plan',...args]);return {run_id:id,environment_id:id,action:'plan',status:'QUEUED'};},
    prepare:async(...args)=>{calls.push(['prepare',...args]);return {run_id:id,environment_id:id,action:'prepare',status:'QUEUED'};},
    activate:async(...args)=>{calls.push(['activate',...args]);return {run_id:id,environment_id:id,action:'activate',status:'QUEUED'};},
    ...overrides};
  const file=path.join(__dirname,'../src/modules/contrack_environments/MaskedDumpPage.vue');
  const parsed=parse(fs.readFileSync(file,'utf8'),{filename:file});assert.deepEqual(parsed.errors,[]);
  const script=compileScript(parsed.descriptor,{id:'masked-page'});
  const code=ts.transpileModule(script.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2021}}).outputText;
  const mod={exports:{}};
  new Function('require','module','exports',code)(name=>name==='vue'?vue:name==='./maskedDumpApi'?{maskedDumpApi:api}:(()=>{throw Error(name);})(),mod,mod.exports);
  let state;
  const app=renderer.createApp({setup(){state=mod.exports.default.setup({}, {expose(){}});return()=>null;}});app.mount({});
  t.after(()=>app.unmount());return {state,data,env,calls,parsed,file};
}

test('masked dump workflow requires a matching reviewed plan and compatible WAR',async t=>{
  const {state,calls}=mount(t);await flush();await state.view(id);
  assert.equal(state.planMatches.value,true);assert.equal(state.warId.value,'war520');
  assert.equal(state.canPrepare.value,true);
  state.branches.value=['b2'];await flush();
  assert.equal(state.planMatches.value,false);assert.equal(state.canPrepare.value,false);
  await state.act('prepare');assert.deepEqual(calls,[]);
  await state.act('plan');assert.equal(calls[0][0],'plan');assert.deepEqual(calls[0][2],[{project_id:'p1',branch_uuid:'b2'}]);
});

test('background refresh retains action errors until another explicit action',async t=>{
  const {state}=mount(t,{prepare:async()=>{throw Error('SVN service unavailable');}});await flush();await state.view(id);
  await state.act('prepare');assert.match(state.requestError.value,/SVN service unavailable/);
  await state.refresh();assert.match(state.requestError.value,/SVN service unavailable/);
});

test('GitHub conversion is opt-in and changing policy requires a new reviewed plan',async t=>{
  const {state,calls}=mount(t);await flush();await state.view(id);
  assert.equal(state.repositoryMode.value,'preserve');assert.equal(state.canPrepare.value,true);
  state.repositoryMode.value='github_to_svn';await flush();
  assert.equal(state.planMatches.value,false);assert.equal(state.canPrepare.value,false);
  await state.act('prepare');assert.deepEqual(calls,[]);
  await state.act('plan');assert.equal(calls[0][3],'github_to_svn');
});

test('a saved conversion plan restores policy and exposes source to SVN mapping',async t=>{
  const env=environment();env.plan.repository_mode='github_to_svn';
  env.plan.summary.converted_repositories=1;
  env.plan.repositories=[{key:'r1',repo_name:'Demo',repository:'GitHub',source_type:'GitHub',target_type:'Subversion',converted:true,selected:true,target_url:'svn://demo/repo'}];
  env.plan.bindings=[{...scope,repository_key:'r1',source_path:'refs/heads/main',path:'branches/main',converted:true}];
  const {state,parsed}=mount(t,{environment:async()=>structuredClone(env)});await flush();await state.view(id);
  assert.equal(state.repositoryMode.value,'github_to_svn');assert.equal(state.planMatches.value,true);
  assert.equal(state.selected.value.plan.bindings[0].path,'branches/main');
  assert.match(parsed.descriptor.template.content,/binding\.source_path/);
  assert.match(parsed.descriptor.template.content,/repo\.target_type/);
});

test('activation is blocked for analyzed or blocked environments',async t=>{
  const {state,calls}=mount(t);await flush();await state.view(id);
  state.selected.value.status='BLOCKED';await state.act('activate');assert.deepEqual(calls,[]);
  state.selected.value.status='READY';await state.act('activate');assert.equal(calls[0][0],'activate');
});

test('an unknown schema requires an explicit WAR choice',async t=>{
  const value=environment();delete value.schema_version;delete value.war;
  const {state}=mount(t,{environment:async()=>value});await flush();await state.view(id);
  assert.equal(state.warId.value,'');assert.equal(state.canPrepare.value,false);
  state.warId.value='war520';assert.equal(state.canPrepare.value,true);
});

test('disabled host preserves saved environment rows and explains disabled actions',async t=>{
  const response={enabled:true,busy:false,configuration_error:'Enable masked_dumps on host',host:null,
    max_upload_bytes:1024,items:[environment()],jobs:[],total:1,offset:0,limit:5,wars:[]};
  const {state}=mount(t,{overview:async()=>response});await flush();
  assert.equal(state.overview.value.items.length,1);assert.equal(state.enabled.value,false);
  assert.match(state.disabledReason.value,/Enable masked_dumps/);
});

test('upload rejects the wrong type and size without sending a request',async t=>{
  let sent=0;const {state}=mount(t,{import:async()=>{sent++;}});await flush();
  state.name.value='Customer';state.file.value={name:'input.sql',size:20};await state.importDump();
  assert.equal(sent,0);assert.match(state.requestError.value,/custom/);
  state.file.value={name:'input.dump',size:2*1024**3};await state.importDump();
  assert.equal(sent,0);assert.match(state.requestError.value,/giới hạn/);
});

test('queued prepare cannot be submitted twice and follows its own job while host state catches up',async t=>{
  let finish;let requests=0;
  const {state}=mount(t,{prepare:()=>{requests++;return new Promise(r=>{finish=r;});},
    job:async()=>({run_id:id,environment_id:id,action:'prepare',status:'RUNNING',created_at:'2026-12-24T01:01:01Z'})});
  await flush();await state.view(id);
  const pending=state.act('prepare');await state.act('prepare');assert.equal(requests,1);
  finish({run_id:id,environment_id:id,action:'prepare',status:'QUEUED',created_at:'2026-12-24T01:01:01Z'});await pending;
  assert.equal(state.selectedJob.value.action,'prepare');assert.equal(state.busy.value,true);
});

test('screen compiles and distinguishes DB/repository checks from client parse verification',t=>{
  const {parsed,file}=mount(t);
  const result=compileTemplate({source:parsed.descriptor.template.content,filename:file,id:'masked-page'});
  assert.deepEqual(result.errors,[]);
  const template=parsed.descriptor.template.content;
  assert.match(template,/chưa được xác nhận tự động/);assert.match(template,/Quay lại môi trường trước/);
  assert.match(template,/No\./);assert.match(template,/Kiểm tra gần nhất/);
});

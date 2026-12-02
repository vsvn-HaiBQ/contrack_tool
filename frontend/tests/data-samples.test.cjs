const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const { parse, compileScript } = require('@vue/compiler-sfc');
const ts = require('typescript');
const vue = require('vue');
const renderer = vue.createRenderer({ createElement: type => ({type}), createText: text => ({text}), createComment: () => ({}),
  setText(){},setElementText(){},patchProp(){},insert(){},remove(){},parentNode(){},nextSibling(){} });
const flush = async () => { await new Promise(r=>setImmediate(r)); await vue.nextTick(); };
function mount(t, overrides={}) {
  const calls=[];
  const data={enabled:true,ready:true,busy:false,profiles:[{id:'profile-1',profile:{name:'Customer A',schema_version:'5.2.0',tables:[]}}],datasets:[],jobs:[]};
  const job={run_id:'20261202T100000-aaaaaaaaaaaa',action:'preview',status:'QUEUED',result:{plan:{tables:[],issues:[],warnings:[],additional_rows:10}}};
  const api={overview:async()=>data,job:async()=>({...job,status:'SUCCESS'}),
    preview:async(...args)=>{calls.push(['preview',...args]);return {...job};},
    build:async id=>{calls.push(['build',id]);return {...job,action:'build'};},
    importProfile:async p=>{calls.push(['import',p]);return data.profiles[0];},
    action:async(...args)=>{calls.push(args);return {...job,action:args[0]};},...overrides};
  const file=path.join(__dirname,'../src/modules/contrack_environments/DataSamplesPanel.vue');
  const parsed=parse(fs.readFileSync(file,'utf8'),{filename:file});
  assert.deepEqual(parsed.errors,[]);
  const script=compileScript(parsed.descriptor,{id:'samples-panel'});
  const code=ts.transpileModule(script.content,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2021}}).outputText;
  const mod={exports:{}};
  new Function('require','module','exports',code)(id=>{
    if(id==='vue')return vue;
    if(id==='./sampleApi')return {samplesApi:api};
    throw Error('Unexpected dependency '+id);
  },mod,mod.exports);
  const props=vue.reactive({environment:{status:'RUNNING',database:'ct_source',war:'WAR-1'},busy:false});
  let state;
  const emits=[];
  const app=renderer.createApp({setup(){state=mod.exports.default.setup(props,{expose(){},emit:e=>emits.push(e)});return()=>null;}});
  app.mount({});t.after(()=>app.unmount());
  return {state,props,data,calls,job,emits};
}

test('samples require a RUNNING environment and cannot preview while shared environment lock is busy',async t=>{
  const {state,props,calls}=mount(t);await flush();
  props.environment.status='UNKNOWN';await state.preview();assert.equal(calls.length,0);
  props.environment.status='RUNNING';props.busy=true;await state.preview();assert.equal(calls.length,0);
});

test('preview freezes selected values, blocks duplicate clicks immediately and gates build on completed preview',async t=>{
  const {state,calls}=mount(t);await flush();
  await state.build();assert.equal(calls.length,0);
  state.scale.value=10;state.seed.value=42;
  await state.preview();await state.preview();
  assert.deepEqual(calls,[['preview','profile-1',10,42]]);
  assert.equal(state.locked.value,true);
  await state.refresh();assert.equal(state.canBuild.value,true);
  await state.build();assert.deepEqual(calls[1],['build','20261202T100000-aaaaaaaaaaaa']);
});

test('changing profile inputs or source DB invalidates preview',async t=>{
  const {state,props}=mount(t);await flush();await state.preview();await state.refresh();
  assert.ok(state.plan.value);
  state.scale.value=25;await flush();assert.equal(state.plan.value,undefined);
  state.previewJob.value={status:'SUCCESS',result:{plan:{issues:[]}}};
  props.environment.database='ct_other';await flush();assert.equal(state.plan.value,undefined);
});

test('a preview with blockers cannot build',async t=>{
  const {state,calls}=mount(t);await flush();
  state.previewJob.value={status:'SUCCESS',result:{plan:{issues:['cyclic foreign keys']}}};
  await state.build();assert.equal(calls.length,0);
});

test('activation requires a validated dataset and explicit selection of its confirmation',async t=>{
  const {state,data,calls}=mount(t);await flush();
  data.datasets.push({id:'dataset-1',status:'BUILT'});
  await state.datasetAction('activate','dataset-1');assert.equal(calls.length,0);
  data.datasets[0].status='VALIDATED';
  await state.datasetAction('activate','dataset-1');assert.equal(calls.length,0);
  state.activationId.value='dataset-1';
  await state.datasetAction('activate','dataset-1');assert.deepEqual(calls,[['activate','dataset-1']]);
});

test('oversized or malformed imported JSON is rejected before any API mutation',async t=>{
  const {state,calls}=mount(t);await flush();
  const event=file=>({target:{files:[file],value:'profile.json'}});
  await state.importFile(event({size:1_000_001,text:async()=>'{ }'}));assert.match(state.error.value,/1 MB/);
  await state.importFile(event({size:10,text:async()=>'{ invalid'}));assert.equal(calls.length,0);
});

test('finished sample jobs notify parent to refresh runtime/catalog and retain job errors',async t=>{
  const {state,job,emits}=mount(t,{job:async()=>({run_id:'20261202T100000-aaaaaaaaaaaa',status:'FAILED',error:{code:'SAMPLE_SOURCE_CHANGED',message:'Source changed'}})});
  await flush();state.selectedJob.value={...job};await state.refresh();
  assert.equal(state.selectedJob.value.error.code,'SAMPLE_SOURCE_CHANGED');assert.deepEqual(emits,['updated']);
});

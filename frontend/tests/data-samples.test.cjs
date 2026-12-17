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

async function renderPanel(state, props) {
  const file=path.join(__dirname,'../src/modules/contrack_environments/DataSamplesPanel.vue');
  const parsed=parse(fs.readFileSync(file,'utf8'),{filename:file});
  const compiled=require('@vue/compiler-sfc').compileTemplate({source:parsed.descriptor.template.content,filename:file,id:'h2-statistics'});
  assert.deepEqual(compiled.errors,[]);
  const code=ts.transpileModule(compiled.code,{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2021}}).outputText;
  const mod={exports:{}};
  new Function('require','module','exports',code)(require,mod,mod.exports);
  const app=vue.createSSRApp({props:['environment','busy'],setup:()=>({...state}),render:mod.exports.render},props);
  return require('@vue/server-renderer').renderToString(app);
}

test('datasets render five newest builds with row numbers, build time and latest validation status',async t=>{
  const {state,props,data}=mount(t);await flush();
  data.datasets=Array.from({length:7},(_,i)=>({id:'dataset-'+i,database:'ct_ds_record_'+i,
    status:'VALIDATED',created_at:`2026-12-16T10:00:00.00000${i}Z`,
    built_at:`2026-12-16T10:00:0${i}Z`,plan:{profile:{name:'Sample '+i}},
    latest_validation:i===6?{run_id:'validation-latest',status:'FAILED',created_at:'2026-12-16T11:00:00Z'}:null}));
  await state.refresh();
  assert.deepEqual(state.visibleDatasets.value.map(d=>d.id),['dataset-6','dataset-5','dataset-4','dataset-3','dataset-2']);
  const html=await renderPanel(state,props);
  const body=html.split('<tbody>')[1].split('</tbody>')[0];
  assert.equal((body.match(/<tr\b/g)||[]).length,5);
  assert.match(html,/>No\.</);assert.match(html,/>Built at</);assert.match(html,/>Latest validation</);
  assert.match(body,/>1<\/td>/);assert.match(body,/>5<\/td>/);
  assert.match(body,/ct_ds_record_6/);assert.doesNotMatch(body,/ct_ds_record_[01]/);
  assert.match(body,/FAILED/);assert.match(body,/VALIDATED/);
  assert.match(body,/datetime="2026-12-16T10:00:06Z"/);
  assert.match(body,/—/);
});

test('H2 statistics render unavailable counters and preserve measured zero',async t=>{
  const {state,props}=mount(t);await flush();
  const statistics={status:'Estimated',reason:null,is_sample:false,table_bytes:null,index_bytes:null,dead_tuples:null,index_scans:0};
  state.previewJob.value={status:'SUCCESS',result:{plan:{tables:[{schema:'public',name:'items',rows:6,existing:1,target:6,additional:5,protected:false,statistics,source_existing:18,baseline_excluded:17}],issues:[],warnings:[],additional_rows:5}}};
  const html=await renderPanel(state,props);
  assert.match(html,/Table: Not available bytes; indexes: Not available bytes/);
  assert.match(html,/Dead tuples: Not available; index scans: 0/);
  assert.match(html,/17 baseline rows excluded from sample \(missing project\); source DB retained/);
});

test('scoped status adjustment reports measured sixteen, planned one and fifteen not generated',async t=>{
  const {state,props}=mount(t);await flush();
  state.previewJob.value={status:'SUCCESS',result:{plan:{tables:[],issues:[],warnings:[],additional_rows:2,
    diagnostics:{unseeded_tables:[],missing_tables:[],relationship_limits:[{
      table:'public.inter_process_trace_status',parent:'public.inter_process_trace',parent_target:1,
      requested_target:16,target:1,not_generated_rows:15,baseline_retained:false,where:{project_id:'demo',branch_uuid:'main'}}]}}}};
  const html=await renderPanel(state,props);
  assert.match(html,/Relationship limits applied/);assert.match(html,/imported target 16 → planned 1/);
  assert.match(html,/15 requested rows not generated/);assert.match(html,/demo \/ main/);
  assert.match(html,/Original imported counts are retained/);
});

test('tree-files audit displays product UUIDs, tag context and blocks an invalid plan',async t=>{
  const {state,props}=mount(t);await flush();await importJson(state);
  state.previewJob.value={status:'SUCCESS',result:{plan:{tables:[],issues:['Duplicate product in tree-files'],warnings:[],additional_rows:0,
    diagnostics:{unseeded_tables:[],missing_tables:[],tree_files_audit:[{table:'public.tree',where:{project_id:'demo',branch_uuid:'main'},blocking:true,
      unfiltered_duplicates:[{product_uuid:'duplicated-product'}],same_tag_duplicates:[{product_uuid:'duplicated-product',tag_uuid:'tag-a'}],
      user_tag_duplicates:[{product_uuid:'duplicated-product',user_id:'demo-user'}],current_mapping_conflicts:[]}]}}}};
  const html=await renderPanel(state,props);
  assert.match(html,/Tree-files \/ user-tag audit/);assert.match(html,/duplicated-product/);assert.match(html,/tag-a/);
  assert.match(html,/demo-user/);assert.match(html,/Blocked: inspect UUIDs below/);assert.equal(state.canBuild.value,false);
});
const importJson = (state, rows=204) => state.importFile({target:{files:[{
  name:'input.json',size:200,text:async()=>JSON.stringify({format_version:1,name:'Input data',schema_version:'5.2.0',
    tables:[{schema:'public',name:'ai_booking_training',rows}]})}],value:'input.json'}});
function mount(t, overrides={}) {
  const calls=[];
  const data={enabled:true,ready:true,busy:false,profiles:[{id:'profile-1',profile:{name:'Customer A',schema_version:'5.2.0',tables:[]}}],datasets:[],jobs:[]};
  const job={run_id:'20261202T100000-aaaaaaaaaaaa',action:'preview',status:'QUEUED',result:{plan:{tables:[],issues:[],warnings:[],additional_rows:10}}};
  const api={overview:async()=>data,job:async()=>({...job,status:'SUCCESS'}),
    preview:async(...args)=>{calls.push(['preview',...args]);return {...job};},
    build:async id=>{calls.push(['build',id]);return {...job,action:'build'};},
    importProfile:async p=>{calls.push(['import',p]);return data.profiles[0];},
    importCsv:async(...args)=>{calls.push(['importCsv',...args]);return data.profiles[0];},
    importZip:async file=>{calls.push(['importZip',file.name]);return data.profiles[0];},
    parentTargets:async(...args)=>{calls.push(['parents',...args]);return {id:'profile-derived',profile:{name:'Parent targets',source_model:{id:'contrack-5.2.0'}}};},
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
  await importJson(state);calls.length=0;
  props.environment.status='UNKNOWN';await state.preview();assert.equal(calls.length,0);
  props.environment.status='RUNNING';props.busy=true;await state.preview();assert.equal(calls.length,0);
});

test('preview uses the imported file with backend defaults, blocks duplicate clicks and gates build on completed preview',async t=>{
  const {state,calls}=mount(t);await flush();
  await state.build();assert.equal(calls.length,0);
  await importJson(state);calls.length=0;
  await state.preview();await state.preview();
  assert.deepEqual(calls,[['preview','profile-1']]);
  assert.equal(state.locked.value,true);
  await state.refresh();assert.equal(state.canBuild.value,true);
  await state.build();assert.deepEqual(calls[1],['build','20261202T100000-aaaaaaaaaaaa']);
});

test('reimporting a file invalidates preview, and changing environments requires a fresh import',async t=>{
  const {state,props,calls}=mount(t);await flush();
  await state.preview();assert.equal(calls.length,0);assert.equal(state.profileId.value,'');
  await importJson(state);await state.preview();await state.refresh();
  assert.ok(state.plan.value);
  await importJson(state,300);await flush();assert.equal(state.plan.value,undefined);
  state.previewJob.value={status:'SUCCESS',result:{plan:{issues:[]}}};
  props.environment.database='ct_other';await flush();assert.equal(state.plan.value,undefined);
  await state.refresh();assert.equal(state.profileId.value,'');assert.equal(state.importedFile.value,null);
  const before=calls.length;await state.preview();assert.equal(calls.length,before);
});

test('a preview with blockers cannot build',async t=>{
  const {state,calls}=mount(t);await flush();
  state.previewJob.value={status:'SUCCESS',result:{plan:{issues:['cyclic foreign keys']}}};
  await state.build();assert.equal(calls.length,0);
});

test('scoped ZIP requires explicit destinations and a fresh preview after applying them',async t=>{
  const {state,props,calls}=mount(t,{scopeMappings:async(...args)=>{
    calls.push(['scopes',...args]);return {id:'profile-scoped',profile:{name:'Mapped sample',source_model:{id:'contrack-5.2.0'}}};
  }});await flush();await importJson(state);
  const distribution={source_contexts:[{project:'customer-p',branch:'customer-b'}],mappings:[],
    available_contexts:[{schema:'public',project:'demo-p',branch:'demo-b',project_name:'Demo',branch_name:'Main'}]};
  const planned={tables:[],diagnostics:{scope_distribution:distribution,unseeded_tables:[],missing_tables:[]},issues:['Choose destination'],warnings:[],additional_rows:0};
  state.previewJob.value={run_id:'preview-scoped',status:'SUCCESS',result:{plan:planned}};await flush();
  assert.equal(state.canBuild.value,false);assert.equal(state.canSetScopes.value,false);
  const html=await renderPanel(state,props);assert.match(html,/Destination project \/ branch/);assert.match(html,/Choose an existing destination/);
  state.scopeChoices.value[state.scopeKey(distribution.source_contexts[0])]=JSON.stringify(['demo-p','demo-b']);
  assert.equal(state.canSetScopes.value,true);await state.applyScopeMappings();
  assert.deepEqual(calls.at(-1),['scopes','preview-scoped',[{project:'customer-p',branch:'customer-b',target_project:'demo-p',target_branch:'demo-b'}]]);
  assert.equal(state.profileId.value,'profile-scoped');assert.equal(state.plan.value,undefined);assert.equal(state.canBuild.value,false);
  assert.match(state.scopeNotice.value,/Preview/);
  distribution.mappings=[{project:'customer-p',branch:'customer-b',target_project:'demo-p',target_branch:'demo-b'}];
  state.previewJob.value={run_id:'new-preview',status:'SUCCESS',result:{plan:{...planned,issues:[]}}};await flush();
  assert.equal(state.canBuild.value,true);
  state.scopeChoices.value[state.scopeKey(distribution.source_contexts[0])]='';assert.equal(state.canBuild.value,false);
});

test('failed destination edits retain their error and the current plan through polling',async t=>{
  const {state}=mount(t,{scopeMappings:async()=>{throw Error('Destination unavailable');}});await flush();await importJson(state);
  const context={project:'customer',branch:'branch'};
  state.previewJob.value={run_id:'preview-scope',status:'SUCCESS',result:{plan:{tables:[],issues:['Choose destination'],warnings:[],additional_rows:0,
    diagnostics:{scope_distribution:{source_contexts:[context],mappings:[],available_contexts:[{schema:'public',project:'demo',branch:'main'}]}}}}};await flush();
  state.scopeChoices.value[state.scopeKey(context)]=JSON.stringify(['demo','main']);await state.applyScopeMappings();await state.refresh();
  assert.match(state.scopeError.value,/Destination unavailable/);assert.ok(state.plan.value);assert.equal(state.canBuild.value,false);
});

test('parent targets create a new recipe, invalidate the old plan and require a new preview before build',async t=>{
  const {state,calls,job}=mount(t);await flush();await importJson(state);calls.length=0;
  state.previewJob.value={...job,status:'SUCCESS',result:{plan:{issues:['Missing parent'],diagnostics:{required_seed_tables:[
    {table:'public.attribute_setting',can_set_target:true}, {table:'public.contrack_user',can_set_target:false}]}}}};
  await flush();assert.equal(state.canSetParentTargets.value,true);
  state.parentTargets.value['public.attribute_setting']=0;await state.applyParentTargets();assert.equal(calls.length,0);
  state.parentTargets.value['public.attribute_setting']=8;await state.applyParentTargets();
  assert.deepEqual(calls,[['parents',job.run_id,[{schema:'public',table:'attribute_setting',rows:8}]]]);
  assert.equal(state.profileId.value,'profile-derived');assert.equal(state.plan.value,undefined);assert.equal(state.canBuild.value,false);
  assert.match(state.parentNotice.value,/new recipe/);
});

test('failed parent-target edits retain the plan and their error through polling',async t=>{
  const {state,job}=mount(t,{parentTargets:async()=>{throw Error('The environment changed');}});
  await flush();await importJson(state);
  state.previewJob.value={...job,status:'SUCCESS',result:{plan:{issues:['Missing parent'],diagnostics:{required_seed_tables:[{table:'public.attribute_setting',can_set_target:true}]}}}};
  await flush();await state.applyParentTargets();assert.match(state.parentError.value,/environment changed/);
  await state.refresh();assert.match(state.parentError.value,/environment changed/);assert.ok(state.plan.value);
  assert.equal(state.canBuild.value,false);
});

test('preview adopts the resolved model/profile for an old input and waits for the new plan before build',async t=>{
  const {state,calls,job}=mount(t,{preview:async id=>{calls.push(['preview',id]);return {...job,resolved_profile:{id:'profile-520-model',name:'Resolved',schema_version:'5.2.0',source_model:'contrack-5.2.0'}};}});
  await flush();await importJson(state);assert.equal(state.importedFile.value.model,undefined);
  await state.preview();assert.equal(state.profileId.value,'profile-520-model');assert.equal(state.importedFile.value.model,'contrack-5.2.0');
  assert.equal(state.previewJob.value.status,'QUEUED');assert.equal(state.canBuild.value,false);
  await state.refresh();assert.equal(state.canBuild.value,true);
  await state.build();assert.deepEqual(calls.at(-1),['build',job.run_id]);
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
  await state.importFile(event({size:1_000_001,text:async()=>'{ }'}));assert.match(state.importError.value,/1 MB/);
  await state.importFile(event({size:10,text:async()=>'{ invalid'}));assert.equal(calls.length,0);
});

test('CSV import sends the original measurements to the server and derives a profile name from the filename',async t=>{
  const {state,calls}=mount(t);await flush();
  const content='\ufeffstatus,reason,is_sample,schema,table,estimated_rows,table_bytes,index_bytes,dead_tuples,index_scans\r\nEstimated,None,FALSE,public,admin_user,2,8192,49152,6,0\r\n';
  const input={files:[{name:'Customer DB.CSV',size:content.length,text:async()=>content}],value:'Customer DB.CSV'};
  await state.importFile({target:input});
  assert.deepEqual(calls,[['importCsv','Customer DB',content]]);
  assert.equal(input.value,'');assert.equal(state.error.value,'');assert.equal(state.profileId.value,'profile-1');
});

test('failed CSV import stops preview/build and keeps its error through refresh until a successful import',async t=>{
  const {state,calls}=mount(t,{importCsv:async()=>{throw Error('CSV row 3: estimated_rows must be a nonnegative integer.');}});
  await flush();await importJson(state);await state.preview();await state.refresh();
  assert.equal(state.canBuild.value,true);calls.length=0;
  const input={files:[{name:'customer.csv',size:10,text:async()=> 'invalid'}],value:'customer.csv'};
  await state.importFile({target:input});
  assert.match(state.importError.value,/customer.csv.*CSV row 3/);assert.equal(state.profileId.value,'');
  assert.equal(state.importedFile.value,null);assert.equal(state.plan.value,undefined);assert.equal(state.canBuild.value,false);
  const error=state.importError.value;
  await state.preview();await state.build();
  for(let i=0;i<3;i++){await state.refresh();assert.equal(state.importError.value,error);}
  assert.equal(state.sending.value,false);assert.equal(input.value,'');assert.equal(calls.length,0);
  await importJson(state);
  assert.equal(state.importError.value,'');assert.equal(state.profileId.value,'profile-1');
});

test('a refresh already in flight cannot erase an import error',async t=>{
  let finishRefresh;
  let pending=false;
  const data={enabled:true,ready:true,busy:false,profiles:[],datasets:[],jobs:[]};
  const {state}=mount(t,{overview:async()=>pending?await new Promise(resolve=>{finishRefresh=resolve;}):data,
    importCsv:async()=>{throw Error('CSV row 3: estimated_rows is empty.');}});
  await flush();pending=true;const refreshing=state.refresh();
  await state.importFile({target:{files:[{name:'broken.csv',size:10,text:async()=> 'invalid'}],value:'broken.csv'}});
  const error=state.importError.value;assert.match(error,/CSV row 3/);
  finishRefresh(data);await refreshing;
  assert.equal(state.importError.value,error);assert.equal(state.canBuild.value,false);
});

test('JSON profiles and UTF-8 BOM JSON remain importable',async t=>{
  const {state,calls}=mount(t);await flush();
  const profile={format_version:1,name:'Advanced rules',schema_version:'5.2.0',tables:[]};
  await state.importFile({target:{files:[{name:'advanced.json',size:100,text:async()=> '\ufeff'+JSON.stringify(profile)}],value:'advanced.json'}});
  assert.deepEqual(calls,[['import',profile]]);
});

test('binary ZIP import uses multipart API without reading the file as text and keeps its summary',async t=>{
  const collection={name:'Collection',table_count:155,measured_table_count:87,unavailable_table_count:68};
  const {state,calls}=mount(t,{importZip:async file=>{calls.push(['zip',file.name]);return {id:'profile-zip',profile:{name:'Collection'},collection};}});
  await flush();
  const input={files:[{name:'collection.ZIP',size:2_000_000,text:async()=>{throw Error('Binary ZIP must not be decoded');}}],value:'zip'};
  await state.importFile({target:input});
  assert.deepEqual(calls,[['zip','collection.ZIP']]);assert.equal(state.profileId.value,'profile-zip');
  assert.deepEqual(state.importedFile.value.collection,collection);assert.equal(input.value,'');
});

test('successful switch restores only its explicitly linked ZIP after reload and never overrides a new import',async t=>{
  const {state,props,data}=mount(t);await flush();
  props.environment.run_id='switch-1';
  data.switch_profile={run_id:'switch-1',imported:{id:'profile-linked',profile:{name:'Linked',source_model:{id:'contrack-5.2.2'}},collection:{name:'collection.zip'}}};
  await state.refresh();assert.equal(state.profileId.value,'profile-linked');assert.equal(state.importedFile.value.name,'collection.zip');
  await importJson(state);await state.refresh();assert.equal(state.profileId.value,'profile-1');
  props.environment.run_id='switch-2';await flush();await state.refresh();assert.equal(state.profileId.value,'');
  data.switch_profile={run_id:'switch-2',imported:{id:'profile-next',profile:{name:'Next'}}};
  await state.refresh();assert.equal(state.profileId.value,'profile-next');
});

test('ZIP import errors survive polling and block a prior successful plan',async t=>{
  const {state}=mount(t,{importZip:async()=>{throw Error('ZIP table measurements disagree');}});
  await flush();await importJson(state);await state.preview();await state.refresh();assert.equal(state.canBuild.value,true);
  await state.importFile({target:{files:[{name:'bad.zip',size:20}],value:'bad.zip'}});
  const error=state.importError.value;assert.match(error,/disagree/);await state.refresh();
  assert.equal(state.importError.value,error);assert.equal(state.profileId.value,'');assert.equal(state.canBuild.value,false);
});

test('the imported model label follows the current file instead of carrying over to generic profiles',async t=>{
  let first=true;
  const {state}=mount(t,{importProfile:async()=>({id:'source-profile',profile:{name:'Sample',schema_version:'5.2.2',
    ...(first?{source_model:{id:'contrack-5.2.2'}}:{})}})});
  await flush();await importJson(state);
  assert.equal(state.importedFile.value.model,'contrack-5.2.2');
  first=false;await importJson(state);
  assert.equal(state.importedFile.value.model,undefined);
});

test('finished sample jobs notify parent to refresh runtime/catalog and retain job errors',async t=>{
  const {state,job,emits}=mount(t,{job:async()=>({run_id:'20261202T100000-aaaaaaaaaaaa',status:'FAILED',error:{code:'SAMPLE_SOURCE_CHANGED',message:'Source changed'}})});
  await flush();state.selectedJob.value={...job};await state.refresh();
  assert.equal(state.selectedJob.value.error.code,'SAMPLE_SOURCE_CHANGED');assert.deepEqual(emits,['updated']);
});

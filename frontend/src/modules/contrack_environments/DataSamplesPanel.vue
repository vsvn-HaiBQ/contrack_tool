<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { Environment } from "./api";
import { samplesApi } from "./sampleApi";
import type { CustomerCollection, SampleJob, SamplesOverview } from "./sampleApi";

const props = defineProps<{ environment: Environment | null; busy: boolean }>();
const emit = defineEmits<{ updated: [] }>();
const overview = ref<SamplesOverview | null>(null);
const error = ref("");
const importError = ref("");
const sending = ref(false);
const importedFile = ref<{ id: string; name: string; model?: string; collection?: CustomerCollection } | null>(null);
const profileId = computed(() => importedFile.value?.id ?? "");
const previewJob = ref<SampleJob | null>(null);
const selectedJob = ref<SampleJob | null>(null);
const activationId = ref("");
const parentTargets = ref<Record<string, number | string>>({});
const parentError = ref("");
const parentNotice = ref("");
const scopeChoices = ref<Record<string, string>>({});
const scopeError = ref("");
const scopeNotice = ref("");
const refreshing = ref(false);
let disposed = false;
let timer: ReturnType<typeof setTimeout> | undefined;
let selectionRevision = 0;
let lastFinishedJob = "";
let restoredSwitchRun = "";
const running = computed(() => Boolean(selectedJob.value && ["QUEUED", "RUNNING"].includes(selectedJob.value.status)) || (overview.value?.jobs.some(j => ["QUEUED", "RUNNING"].includes(j.status)) ?? false));
const locked = computed(() => sending.value || props.busy || Boolean(overview.value?.busy) || running.value);
const ready = computed(() => props.environment?.status === "RUNNING" && Boolean(overview.value?.ready));
const plan = computed(() => previewJob.value?.status === "SUCCESS" ? previewJob.value.result?.plan : undefined);
const plannedRows = computed(() => plan.value?.tables?.reduce((sum, table) => sum + table.target, 0) ?? 0);
const visibleDatasets = computed(() => [...(overview.value?.datasets ?? [])]
  .sort((a, b) => (Date.parse(b.built_at || b.created_at) || 0) - (Date.parse(a.built_at || a.created_at) || 0))
  .slice(0, 5));
const formatDate = (value?: string | null) => value && Number.isFinite(Date.parse(value)) ? new Date(value).toLocaleString() : "—";
const editableParents = computed(() => [...new Map([...(plan.value?.diagnostics?.configured_parent_targets ?? []), ...(plan.value?.diagnostics?.required_seed_tables ?? [])].filter(p => p.can_set_target).map(p => [p.table, p])).values()]);
const canSetParentTargets = computed(() => ready.value && !locked.value && Boolean(previewJob.value && editableParents.value.length) && editableParents.value.every(p => Number.isInteger(parentTargets.value[p.table]) && Number(parentTargets.value[p.table]) > 0 && Number(parentTargets.value[p.table]) <= 1_000_000_000));
const canBuild = computed(() => ready.value && !locked.value && !scopeChangesPending.value && Boolean(profileId.value && plan.value && !plan.value.issues.length));
const scopedDistribution = computed(() => plan.value?.diagnostics?.scope_distribution);
const scopeKey = (context: { project: string; branch: string }) => JSON.stringify([context.project, context.branch]);
const scopeOptions = (context: { branch: string }) => [...new Map((scopedDistribution.value?.available_contexts ?? [])
  .filter(c => Boolean(c.branch) === Boolean(context.branch)).map(c => [scopeKey(c), c])).values()];
const canSetScopes = computed(() => ready.value && !locked.value && Boolean(scopedDistribution.value?.source_contexts.length)
  && scopedDistribution.value!.source_contexts.every(c => scopeOptions(c).some(option => scopeKey(option) === scopeChoices.value[scopeKey(c)])));
const scopeChangesPending = computed(() => Boolean(scopedDistribution.value?.source_contexts.some(c => {
  const mapping = scopedDistribution.value?.mappings.find(m => m.project === c.project && m.branch === c.branch);
  return !mapping || scopeChoices.value[scopeKey(c)] !== JSON.stringify([mapping.target_project, mapping.target_branch]);
})));
const activation = computed(() => overview.value?.datasets.find(d => d.id === activationId.value));
const profileTemplate = computed(() => JSON.stringify({ format_version: 1, name: "Sample data", schema_version: props.environment?.schema_version || "5.2.0", tables: [{ schema: "public", name: "replace_with_table_name", rows: 1000, protected: false, columns: {}, indexes: [] }] }, null, 2));
const csvTemplate = "status,reason,is_sample,schema,table,estimated_rows,table_bytes,index_bytes,dead_tuples,index_scans\nEstimated,None,FALSE,public,admin_user,2,8192,49152,6,0\nEstimated,None,FALSE,public,ai,6,8192,32768,30,0\nEstimated,None,FALSE,public,ai_booking_training,204,40960,49152,0,0";
const message = (e: unknown) => e instanceof Error ? e.message : "Sample request failed";

function invalidatePreview() {
  selectionRevision++;
  previewJob.value = null;
  activationId.value = "";
  parentError.value = "";
  parentNotice.value = "";
  scopeError.value = "";
  scopeNotice.value = "";
}
watch(scopedDistribution, value => {
  scopeChoices.value = Object.fromEntries((value?.source_contexts ?? []).map(c => {
    const mapped = value?.mappings.find(m => m.project === c.project && m.branch === c.branch);
    return [scopeKey(c), mapped ? JSON.stringify([mapped.target_project, mapped.target_branch]) : ""];
  }));
});
watch(plan, () => { parentTargets.value = Object.fromEntries(editableParents.value.map(p => [p.table, p.target > 0 ? p.target : p.suggested_rows || 1])); });
watch(importedFile, invalidatePreview, { flush: "sync" });
watch([() => props.environment?.database, () => props.environment?.war, () => props.environment?.schema_version, () => props.environment?.run_id], () => {
  importedFile.value = null;
  invalidatePreview();
}, { flush: "sync" });

async function refresh() {
  if (refreshing.value || disposed) return;
  refreshing.value = true;
  try {
    const result = await samplesApi.overview();
    if (disposed) return;
    overview.value = result;
    const linked = result.switch_profile;
    if (linked && linked.run_id === props.environment?.run_id && linked.run_id !== restoredSwitchRun && !sending.value) {
      restoredSwitchRun = linked.run_id;
      if (!importedFile.value && !importError.value) {
        if (linked.error) importError.value = linked.error;
        else if (linked.imported) {
          const saved = linked.imported;
          importedFile.value = { id: saved.id, name: saved.collection?.name || saved.profile.name,
            model: saved.profile.source_model?.id, collection: saved.collection };
        }
      }
    }
    if (selectedJob.value) selectedJob.value = await samplesApi.job(selectedJob.value.run_id);
    if (disposed) return;
    if (previewJob.value && ["QUEUED", "RUNNING"].includes(previewJob.value.status)) {
      const revision = selectionRevision;
      const latest = await samplesApi.job(previewJob.value.run_id);
      if (!disposed && revision === selectionRevision) previewJob.value = latest;
    }
    const completed = selectedJob.value;
    if (completed && !["QUEUED", "RUNNING"].includes(completed.status) && completed.run_id !== lastFinishedJob) {
      lastFinishedJob = completed.run_id;
      emit("updated");
    }
    error.value = "";
  } catch (e) { if (!disposed) error.value = message(e); }
  finally { refreshing.value = false; }
}

async function poll() {
  await refresh();
  if (!disposed) timer = setTimeout(() => void poll(), 3000);
}

async function importFile(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file || !ready.value || sending.value || locked.value) return;
  sending.value = true;
  error.value = "";
  importedFile.value = null;
  invalidatePreview();
  const revision = selectionRevision;
  try {
    const zip = /\.zip$/i.test(file.name);
    if (file.size > (zip ? 5_000_000 : 1_000_000)) throw new Error(zip ? "Customer ZIP must be at most 5 MB." : "Profile must be at most 1 MB.");
    const content = zip ? "" : await file.text();
    if (disposed || revision !== selectionRevision) return;
    const imported = zip ? await samplesApi.importZip(file)
      : /\.csv$/i.test(file.name)
        ? await samplesApi.importCsv(file.name.replace(/\.csv$/i, "").trim().slice(0, 100) || "Customer statistics", content)
        : await samplesApi.importProfile(JSON.parse(content.replace(/^\uFEFF/, "")));
    if (disposed || revision !== selectionRevision) return;
    importedFile.value = { id: imported.id, name: file.name, model: imported.profile.source_model?.id, collection: imported.collection };
    importError.value = "";
    await refresh();
  } catch (e) {
    if (!disposed && revision === selectionRevision) {
      importError.value = `Import failed (${file.name || "selected file"}): ${message(e)} Fix the file and import it again.`;
    }
  }
  finally { sending.value = false; input.value = ""; }
}

async function applyScopeMappings() {
  if (!canSetScopes.value || !previewJob.value || !scopedDistribution.value) return;
  const revision = selectionRevision;
  const mappings = scopedDistribution.value.source_contexts.map(c => {
    const [target_project, target_branch] = JSON.parse(scopeChoices.value[scopeKey(c)]) as [string, string];
    return { project: c.project, branch: c.branch, target_project, target_branch };
  });
  sending.value = true;
  scopeError.value = "";
  try {
    const saved = await samplesApi.scopeMappings(previewJob.value.run_id, mappings);
    if (disposed || revision !== selectionRevision) return;
    importedFile.value = { id: saved.id, name: saved.profile.name, model: saved.profile.source_model?.id, collection: saved.collection };
    scopeNotice.value = "Destinations saved. Run Preview generation plan again to review counts for each destination before Build.";
    await refresh();
  } catch (e) { if (!disposed && revision === selectionRevision) scopeError.value = message(e); }
  finally { sending.value = false; }
}

async function preview() {
  if (!ready.value || locked.value || !profileId.value) return;
  sending.value = true;
  error.value = "";
  const revision = selectionRevision;
  try {
    const job = await samplesApi.preview(profileId.value);
    if (!disposed) {
      selectedJob.value = job;
      if (revision === selectionRevision) {
        if (job.resolved_profile && importedFile.value) importedFile.value = {
          ...importedFile.value, id: job.resolved_profile.id, model: job.resolved_profile.source_model || undefined,
        };
        previewJob.value = job;
      }
    }
  } catch (e) { error.value = message(e); }
  finally { sending.value = false; }
}

async function build() {
  if (!canBuild.value || !previewJob.value) return;
  sending.value = true;
  error.value = "";
  try { selectedJob.value = await samplesApi.build(previewJob.value.run_id); }
  catch (e) { error.value = message(e); }
  finally { sending.value = false; }
}

async function applyParentTargets() {
  if (!canSetParentTargets.value || !previewJob.value) return;
  const revision = selectionRevision;
  const targets = editableParents.value.map(p => {
    const split = p.table.indexOf('.');
    return { schema: p.table.slice(0, split), table: p.table.slice(split + 1), rows: Number(parentTargets.value[p.table]) };
  });
  sending.value = true;
  parentError.value = "";
  try {
    const saved = await samplesApi.parentTargets(previewJob.value.run_id, targets);
    if (disposed || revision !== selectionRevision) return;
    importedFile.value = { id: saved.id, name: saved.profile.name, model: saved.profile.source_model?.id, collection: saved.collection };
    parentNotice.value = "Parent generation targets saved as a new recipe. Run Preview generation plan again before Build; the original customer statistics are retained.";
    await refresh();
  } catch (e) { if (!disposed && revision === selectionRevision) parentError.value = message(e); }
  finally { sending.value = false; }
}

async function datasetAction(action: "validate" | "activate" | "publish", id: string) {
  const dataset = overview.value?.datasets.find(d => d.id === id);
  if (!ready.value || locked.value || !dataset) return;
  if (action === "activate" && (dataset.status !== "VALIDATED" || activationId.value !== id)) return;
  if (action === "validate" && !["BUILT", "VALIDATED"].includes(dataset.status)) return;
  if (action === "publish" && !["VALIDATED", "ACTIVE"].includes(dataset.status)) return;
  sending.value = true;
  error.value = "";
  try { selectedJob.value = await samplesApi.action(action, id); activationId.value = ""; }
  catch (e) { error.value = message(e); }
  finally { sending.value = false; }
}

async function viewJob(id: string) {
  try { selectedJob.value = await samplesApi.job(id); }
  catch (e) { error.value = message(e); }
}

onMounted(() => void poll());
onBeforeUnmount(() => { disposed = true; if (timer) clearTimeout(timer); });
</script>

<template>
  <section class="space-y-4 rounded-2xl border border-neutral-200 bg-white p-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div><h2 class="text-lg font-semibold">Build sample database</h2><p class="mt-1 text-sm text-neutral-500">Customer ZIP → Preview → Build staging DB → Validate → Activate dataset</p></div>
      <button type="button" class="rounded-lg border px-3 py-2 text-sm disabled:opacity-50" :disabled="refreshing" @click="refresh">Refresh samples</button>
    </div>
    <p v-if="!ready" class="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">A successful Switch Version with a RUNNING environment is required. Sample generation does not repair an uncertain deployment.</p>
    <p class="text-sm text-neutral-600">Build uses a separate snapshot of the current DB. The application keeps its current DB until Activate. Changes made after the snapshot are retained in the old DB and are not merged into the sample DB.</p>
    <p v-if="error" role="alert" class="rounded-lg bg-red-50 p-3 text-sm text-red-800">{{ error }}</p>
    <p v-if="importError" role="alert" class="whitespace-pre-wrap rounded-lg bg-red-50 p-3 text-sm text-red-800">{{ importError }}</p>
    <p v-if="parentError" role="alert" class="rounded-lg bg-red-50 p-3 text-sm text-red-800">{{ parentError }}</p>
    <p v-if="parentNotice" role="status" class="rounded-lg bg-blue-50 p-3 text-sm text-blue-900">{{ parentNotice }}</p>
    <p v-if="scopeError" role="alert" class="rounded-lg bg-red-50 p-3 text-sm text-red-800">{{ scopeError }}</p>
    <p v-if="scopeNotice" role="status" class="rounded-lg bg-blue-50 p-3 text-sm text-blue-900">{{ scopeNotice }}</p>
    <fieldset :disabled="!ready || locked" class="space-y-2 disabled:opacity-60">
      <label class="space-y-2 text-sm"><span class="block font-medium">Import customer ZIP (.zip)</span><input type="file" accept=".zip,application/zip" @change="importFile" /></label>
      <p class="text-sm text-neutral-500">Use the ZIP exported by the external customer collection tool. If it was selected for the successful current switch, it is already loaded here. Build inserts synthetic data into a separate DB using the imported row targets and the baseline's structure and seed values.</p>
    </fieldset>
    <details class="text-sm text-neutral-600"><summary>Advanced: import CSV statistics or JSON generation rules</summary><fieldset :disabled="!ready || locked" class="mt-2 disabled:opacity-60"><input aria-label="Advanced CSV or JSON sample input" type="file" accept=".csv,text/csv,.json,application/json" @change="importFile" /></fieldset></details>
    <p class="text-sm text-neutral-600">{{ importedFile ? `Imported file: ${importedFile.name}` : 'Import a customer ZIP, CSV or JSON file to preview and build its data.' }}</p>
    <div v-if="importedFile?.collection" class="space-y-2 rounded-lg border bg-neutral-50 p-3 text-sm">
      <p v-if="importedFile.collection.source_database">Source database: {{ importedFile.collection.source_database }}; sample database: PostgreSQL baseline.</p>
      <p class="font-medium">Customer collection: {{ importedFile.collection.table_count }} tables / {{ importedFile.collection.measured_table_count }} measured / {{ importedFile.collection.unavailable_table_count }} without row counts</p>
      <div v-if="importedFile.collection.distribution" class="space-y-1">
        <p class="font-medium">Project/branch measurements: {{ importedFile.collection.distribution.contexts.length }} contexts. Global database volumes are not used for generation.</p>
        <p v-for="context in importedFile.collection.distribution.contexts" :key="scopeKey(context)">Source: {{ context.project_name || context.project }} [{{ context.project }}] / {{ context.branch_name || context.branch || 'project scope' }} {{ context.branch ? `[${context.branch}]` : '' }}</p>
        <p>Collector scope mode: {{ importedFile.collection.distribution.scope_mode || 'not supplied' }}; section status: {{ importedFile.collection.distribution.status }} / {{ importedFile.collection.distribution.reason }}.</p>
      </div>
      <p>Customer row target total: {{ importedFile.collection.requested_rows.toLocaleString() }} (before model exclusions and recipe adjustments). Import and Preview do not insert data. Target database schema: {{ environment?.schema_version }}. Export format {{ importedFile.collection.format_version }} is separate from the ConTrack version.</p>
      <ul class="list-inside list-disc text-amber-900"><li v-for="warning in importedFile.collection.warnings" :key="warning">{{ warning }}</li></ul>
      <details><summary>Environment information from imported ZIP</summary><div v-for="(metrics, section) in importedFile.collection.metrics" :key="section" class="mt-2"><p class="font-medium">{{ section }}</p><dl class="grid gap-x-4 sm:grid-cols-2"><template v-for="(metric, index) in metrics" :key="`${metric.metric}-${index}`"><dt>{{ metric.metric }} ({{ metric.status }})</dt><dd class="break-all">{{ metric.value ?? 'Not available' }} {{ metric.value == null ? '' : metric.unit }}</dd></template></dl></div></details>
    </div>
    <p v-if="importedFile?.model" class="text-sm text-neutral-600">Sampling model: {{ importedFile.model }}. Source hints are checked against the selected DB catalog during Preview; source evidence is not a live-schema snapshot.</p>
    <p v-else-if="importedFile" class="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">Sampling model: not attached to this input (schema {{ environment?.schema_version || 'unknown' }}). Generation uses database constraints and existing seed rows. Statistics alone do not define relationships or required business values.</p>
    <p class="text-sm text-neutral-500">The latest imported file supplies row targets and rules. Composite keys can expand using a valid baseline row while retaining its project/reference context. Protected tables keep their baseline rows; preview reports unsupported structures and missing seed values before build.</p>
    <details class="text-sm text-neutral-600"><summary>CSV statistics format</summary><p class="my-2">UTF-8 CSV, comma separated, up to 1 MB / 500 tables. The profile uses the current environment's schema version. estimated_rows sets the total target directly. Status accepts Estimated, Exact or Unavailable. Unavailable counts can be blank; those tables retain their baseline rows without additional generation. is_sample is source metadata; FALSE does not exclude a table. Size, dead-tuple and scan counters are kept for comparison; index definitions and generation rules can be supplied using JSON.</p><pre class="overflow-auto rounded-lg bg-neutral-50 p-3 text-xs">{{ csvTemplate }}</pre></details>
    <details class="text-sm text-neutral-600"><summary>Profile JSON format</summary><p class="my-2">Replace the table name with the actual schema table. Optional column rules: constant, choice, sequence, text and uuid. Optional source_model: contrack-5.2.0, contrack-5.2.1 or contrack-5.2.2 uses the bundled project sampling model matching the database schema label. target_mode: minimum preserves larger baseline counts. Optional index definitions use name, columns, unique and method: btree. Unspecified non-key fields reuse a seed row when available.</p><pre class="max-h-64 overflow-auto rounded-lg bg-neutral-50 p-3 text-xs">{{ profileTemplate }}</pre></details>
    <div class="flex gap-3"><button type="button" class="rounded-lg border px-4 py-2 text-sm disabled:opacity-50" :disabled="!ready || locked || !profileId" @click="preview">Preview generation plan</button><button type="button" class="rounded-lg bg-[#3E6AE1] px-4 py-2 text-sm text-white disabled:opacity-50" :disabled="!canBuild" @click="build">Build Data Sample</button></div>
    <div v-if="previewJob?.error" role="alert" class="text-sm text-red-800">{{ previewJob.error.message }} ({{ previewJob.error.code }})</div>
    <div v-if="plan" class="space-y-3">
      <div v-if="plan.diagnostics" class="space-y-2 rounded-lg border p-3 text-sm">
        <p class="font-medium">Generation diagnostics — database schema {{ JSON.stringify(plan.diagnostics.schema_version) }}</p>
        <p>Sampling model: {{ plan.diagnostics.source_model_id || 'not attached' }}; database foreign keys: {{ plan.diagnostics.physical_foreign_keys }}; additional sampling references: {{ plan.diagnostics.sampling_references }}.</p>
        <div v-if="plan.diagnostics.relationship_limits?.length" role="status" class="space-y-2 rounded-lg bg-amber-50 p-3 text-amber-950">
          <p class="font-medium">Relationship limits applied</p>
          <p>Generation respects available parent keys: one status per trace and one new file-bearing tree per unused product. Original imported counts are retained; baseline rows are not deleted.</p>
          <ul class="list-inside list-disc"><li v-for="limit in plan.diagnostics.relationship_limits" :key="`${limit.table}:${JSON.stringify(limit.where)}`">
            {{ limit.table }}<span v-if="limit.where"> ({{ limit.where.project_id }} / {{ limit.where.branch_uuid || 'project scope' }})</span>:
            imported target {{ limit.requested_target.toLocaleString() }} → planned {{ limit.target.toLocaleString() }};
            {{ limit.not_generated_rows.toLocaleString() }} requested rows not generated.
            Parent {{ limit.parent }}: {{ limit.parent_target.toLocaleString() }} planned parent records.
            <span v-if="limit.baseline_retained">Existing status rows exceed the parent count and are retained; invalid baseline references must be reconciled.</span>
          </li></ul>
        </div>
        <details v-if="plan.diagnostics.tree_files_audit?.length" class="rounded-lg border p-3">
          <summary class="font-medium">Tree-files / user-tag audit</summary>
          <p class="my-2">Checks the tree/file join within each destination, preserves tag versions and compares unfiltered and user-tag-filtered projections. An unfiltered-only conflict requires review of the deployed WAR query.</p>
          <div v-for="(audit, index) in plan.diagnostics.tree_files_audit" :key="index" class="space-y-2 border-t py-2">
            <p :class="audit.blocking ? 'text-red-800' : 'text-neutral-700'">{{ audit.table }} · {{ audit.where ? JSON.stringify(audit.where) : 'all selected table scopes' }} · {{ audit.blocking ? 'Blocked: inspect UUIDs below' : 'No blocking tag-context conflicts' }}</p>
            <p>Unfiltered duplicate groups: {{ audit.unfiltered_duplicates.length }}; same-tag groups: {{ audit.same_tag_duplicates.length }}; user/tag groups: {{ audit.user_tag_duplicates.length }}; current mapping conflicts: {{ audit.current_mapping_conflicts.length }}. Results are bounded; 101 groups means the report may be truncated.</p>
            <p v-if="audit.requires_query_verification" class="text-red-800">Confirm the deployed WAR query before continuing. Host setting data_samples.tree_files_query_mode must match the verified query (unfiltered or user_tag). Changing this setting does not change the application query; preserve the tag versions.</p>
            <pre class="max-h-96 overflow-auto rounded bg-neutral-50 p-2 text-xs">{{ JSON.stringify(audit, null, 2) }}</pre>
          </div>
        </details>
        <div v-if="scopedDistribution" class="space-y-3 rounded-lg bg-blue-50 p-3">
          <p class="font-medium">Destination project / branch</p>
          <p>Map each imported scope to an existing baseline destination. Keep users, permissions and configuration from that baseline. Scoped targets retain larger existing counts; other scopes receive no new rows.</p>
          <label v-for="context in scopedDistribution.source_contexts" :key="scopeKey(context)" class="block space-y-1">
            <span class="block">Source {{ context.project }} {{ context.branch ? `/ ${context.branch}` : '(project scope)' }}</span>
            <select v-model="scopeChoices[scopeKey(context)]" :disabled="locked" :aria-label="`Destination for ${context.project} ${context.branch}`" class="w-full rounded border bg-white p-2">
              <option value="">Choose an existing destination</option>
              <option v-for="option in scopeOptions(context)" :key="scopeKey(option)" :value="scopeKey(option)">{{ option.project_name || option.project }} [{{ option.project }}] {{ option.branch ? `/ ${option.branch_name || option.branch} [${option.branch}]` : '(project scope)' }}</option>
            </select>
          </label>
          <button type="button" :disabled="!canSetScopes" class="rounded border border-blue-500 bg-white px-3 py-2 disabled:opacity-50" @click="applyScopeMappings">Apply destinations to a new recipe</button>
          <p v-if="scopeChangesPending">Apply destinations and run Preview again before Build.</p>
        </div>
        <p v-if="!plan.diagnostics.source_model_id && plan.diagnostics.unseeded_tables.length" role="alert" class="text-amber-900">Empty tables need a matching relationship model, valid seed rows or explicit rules. This input has no sampling model. {{ ['5.2.0', '5.2.1', '5.2.2'].includes(plan.diagnostics.schema_version) ? 'Run a new Preview with the updated backend. Recognizable ConTrack inputs resolve to the bundled model for this database schema; old profiles and jobs are retained. The WAR display version may differ from the baseline schema label.' : 'Bundled ConTrack models support database schemas 5.2.0, 5.2.1 and 5.2.2. Check the database baseline/schema label; it is separate from the WAR display version.' }}</p>
        <p v-if="plan.diagnostics.missing_tables.length" role="alert" class="text-red-800">Tables with measured targets missing from the selected schema: {{ plan.diagnostics.missing_tables.join(', ') }}. Check the selected version/baseline against the ZIP; these tables are not created automatically.</p>
        <details v-if="plan.diagnostics.unseeded_tables.length"><summary>Empty tables needing seed values or generation rules ({{ plan.diagnostics.unseeded_tables.length }})</summary><ul class="mt-2 list-inside list-disc text-amber-900"><li v-for="table in plan.diagnostics.unseeded_tables" :key="table.table">{{ table.table }}: {{ table.columns.join(', ') }}</li></ul></details>
        <div v-if="plan.diagnostics.required_seed_tables?.length || editableParents.length" class="space-y-2 rounded-lg bg-amber-50 p-3 text-amber-950">
          <p class="font-medium">Parent table generation targets</p>
          <p>A missing customer measurement does not supply parent records. Prepare valid baseline seed data, or import JSON with explicit targets/rules for these parent tables, then run a new Preview. The tool keeps the imported measurements and does not invent missing business configuration.</p>
          <ul class="list-inside list-disc"><li v-for="parent in plan.diagnostics.required_seed_tables" :key="parent.table">{{ parent.table }}: {{ parent.existing }} existing / {{ parent.target }} planned; customer measurement {{ parent.measurement_status || 'not supplied' }}. Required by {{ parent.required_by.join(', ') }}.</li></ul>
          <fieldset v-if="editableParents.length" :disabled="!ready || locked" class="space-y-2 border-t border-amber-200 pt-3 disabled:opacity-60">
            <p class="font-medium">Set generation targets for required parent tables</p>
            <p>These are sample targets you choose, not customer measurements. Starting suggestions use the planned project/branch scopes and available parent counts; they do not guarantee enough valid key combinations or business values. Review the targets and run Preview again before Build.</p>
            <label v-for="parent in editableParents" :key="parent.table" class="flex flex-wrap items-center gap-3"><span>{{ parent.table }}</span><input v-model.number="parentTargets[parent.table]" type="number" min="1" max="1000000000" step="1" :aria-label="`${parent.table} target rows`" class="w-36 rounded border border-amber-300 bg-white px-2 py-1" /></label>
            <button type="button" :disabled="!canSetParentTargets" class="rounded-lg border border-amber-500 bg-white px-3 py-2 disabled:opacity-50" @click="applyParentTargets">Apply parent targets to a new recipe</button>
          </fieldset>
        </div>
      </div>
      <p class="text-sm font-medium">Planned total in listed tables: {{ plannedRows.toLocaleString() }} · Additional rows to generate: {{ plan.additional_rows.toLocaleString() }}</p>
      <p class="text-sm text-neutral-500">Estimated table/index growth: {{ plan.estimated_growth_bytes == null ? 'unknown for empty tables' : `${(plan.estimated_growth_bytes / 1048576).toFixed(1)} MiB` }}. Staging DB, dump snapshots, WAL and index-build workspace require additional storage.</p>
      <div class="overflow-x-auto"><table class="w-full text-left text-sm"><thead><tr class="border-b"><th class="p-2">Table</th><th class="p-2">Imported rows</th><th class="p-2">Existing</th><th class="p-2">Target</th><th class="p-2">Additional</th></tr></thead><tbody><tr v-for="t in plan.tables" :key="`${t.schema}.${t.name}`" class="border-b"><td class="p-2">{{ t.schema }}.{{ t.name }} {{ t.protected ? '(protected)' : '' }}<p v-if="t.baseline_excluded" class="mt-1 text-xs text-amber-900">{{ t.baseline_excluded.toLocaleString() }} baseline rows excluded from sample (missing project); source DB retained.</p><details v-if="t.statistics" class="mt-1 text-xs text-neutral-500"><summary>Source statistics</summary><p>Table: {{ (t.statistics.table_bytes?.toLocaleString() ?? 'Not available') }} bytes; indexes: {{ (t.statistics.index_bytes?.toLocaleString() ?? 'Not available') }} bytes</p><p>Dead tuples: {{ (t.statistics.dead_tuples?.toLocaleString() ?? 'Not available') }}; index scans: {{ (t.statistics.index_scans?.toLocaleString() ?? 'Not available') }}; is_sample: {{ t.statistics.is_sample ? 'TRUE' : 'FALSE' }}</p><p v-if="t.statistics.reason">Reason: {{ t.statistics.reason }}</p></details></td><td class="p-2">{{ (t.recipe_override ? t.original_rows : t.rows) == null ? 'Not available' : (t.recipe_override ? t.original_rows : t.rows)?.toLocaleString() }}<span v-if="t.recipe_override" class="block text-xs text-blue-800">Recipe target: {{ t.rows?.toLocaleString() }}</span><span v-if="t.statistics" class="block text-xs text-neutral-500">{{ t.statistics.status }}</span></td><td class="p-2">{{ t.existing.toLocaleString() }}</td><td class="p-2">{{ t.target.toLocaleString() }}</td><td class="p-2">{{ t.additional.toLocaleString() }}</td></tr></tbody></table></div>
      <div v-if="scopedDistribution" class="overflow-x-auto">
        <p class="my-2 text-sm font-medium">Counts by destination (other baseline scopes are included only in the total above)</p>
        <table class="w-full text-left text-sm" aria-label="Project and branch sample targets">
          <thead><tr class="border-b"><th class="p-2">Table</th><th class="p-2">Destination project / branch</th><th class="p-2">Imported</th><th class="p-2">Existing</th><th class="p-2">Target</th><th class="p-2">Additional</th></tr></thead>
          <tbody><template v-for="table in plan.tables" :key="`${table.schema}.${table.name}`">
            <tr v-for="target in table.scope_targets" :key="JSON.stringify(target.where)" class="border-b">
              <td class="p-2">{{ table.schema }}.{{ table.name }}</td><td class="p-2">{{ target.where.project_id }} / {{ target.where.branch_uuid || 'project scope' }}</td>
              <td class="p-2">{{ target.rows?.toLocaleString() }}</td><td class="p-2">{{ target.existing.toLocaleString() }}</td><td class="p-2">{{ target.target.toLocaleString() }}</td><td class="p-2">{{ target.additional.toLocaleString() }}</td>
            </tr>
          </template></tbody>
        </table>
      </div>
      <ul v-if="plan.issues.length" role="alert" class="list-inside list-disc text-sm text-red-800"><li v-for="issue in plan.issues" :key="issue">{{ issue }}</li></ul>
      <details v-if="plan.skipped_tables?.length" class="text-sm text-amber-900" open><summary>Tables excluded from this sample ({{ plan.skipped_tables.length }})</summary><ul class="mt-2 list-inside list-disc"><li v-for="table in plan.skipped_tables" :key="`${table.schema}.${table.name}`">{{ table.schema }}.{{ table.name }}: {{ table.reason }}</li></ul></details>
      <details v-if="plan.warnings.length" class="text-sm text-amber-900"><summary>Generation assumptions and index notes</summary><ul class="mt-2 list-inside list-disc"><li v-for="warning in plan.warnings" :key="warning">{{ warning }}</li></ul></details>
    </div>
    <div class="space-y-2 border-t pt-4"><h3 class="font-medium">Datasets</h3>
      <p v-if="!overview?.datasets.length" class="text-sm text-neutral-500">No sample datasets built yet.</p>
      <div v-else class="overflow-x-auto rounded-lg border">
        <table class="w-full text-left text-sm" aria-label="Latest sample datasets">
          <caption class="p-3 text-left text-neutral-500">Latest datasets (up to 5) · times shown in local time</caption>
          <thead class="border-b bg-neutral-50"><tr><th class="p-3">No.</th><th class="p-3">Dataset</th><th class="whitespace-nowrap p-3">Built at</th><th class="p-3">Status</th><th class="whitespace-nowrap p-3">Latest validation</th><th class="p-3">Actions</th></tr></thead>
          <tbody><tr v-for="(d, index) in visibleDatasets" :key="d.id" class="border-b last:border-b-0">
            <td class="p-3 align-top">{{ index + 1 }}</td>
            <td class="p-3 align-top"><p class="font-medium">{{ d.plan.profile.name }}</p><p class="break-all text-neutral-500">{{ d.database }}</p><p v-if="d.published_baseline_id" class="text-emerald-800">Saved baseline: {{ d.published_baseline_id }}</p></td>
            <td class="whitespace-nowrap p-3 align-top"><time :datetime="d.built_at || d.created_at">{{ formatDate(d.built_at || d.created_at) }}</time></td>
            <td class="p-3 align-top">{{ d.status === 'ACTIVE' && environment?.database !== d.database ? 'Previously activated' : d.status }}</td>
            <td class="p-3 align-top"><template v-if="d.latest_validation"><button type="button" class="font-medium underline underline-offset-2" :class="d.latest_validation.status === 'SUCCESS' ? 'text-emerald-800' : d.latest_validation.status === 'FAILED' ? 'text-red-800' : 'text-amber-900'" @click="viewJob(d.latest_validation.run_id)">{{ d.latest_validation.status }}</button><p class="whitespace-nowrap text-xs text-neutral-500">{{ formatDate(d.latest_validation.completed_at || d.latest_validation.created_at) }}</p></template><span v-else class="text-neutral-500">—</span></td>
            <td class="p-3 align-top"><div class="flex flex-wrap gap-2"><button type="button" class="rounded border px-3 py-2 disabled:opacity-50" :disabled="!ready || locked || !['BUILT', 'VALIDATED'].includes(d.status)" @click="datasetAction('validate', d.id)">Validate</button><button type="button" class="rounded border px-3 py-2 disabled:opacity-50" :disabled="!ready || locked || d.status !== 'VALIDATED'" @click="activationId = d.id">Activate dataset</button><button type="button" class="rounded border px-3 py-2 disabled:opacity-50" :disabled="!ready || locked || !['VALIDATED', 'ACTIVE'].includes(d.status) || Boolean(d.published_baseline_id)" @click="datasetAction('publish', d.id)">Save validated snapshot as baseline</button></div></td>
          </tr></tbody>
        </table>
      </div>
    </div>
    <div v-if="activation" role="alertdialog" aria-label="Activate sample dataset" class="space-y-3 rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm">
      <p>Activate <strong>{{ activation.database }}</strong>? Tomcat will briefly stop and restart with this DB. The current DB is retained for rollback. WAR and repository settings are retained.</p>
      <div class="flex gap-3"><button type="button" class="rounded bg-[#3E6AE1] px-3 py-2 text-white disabled:opacity-50" :disabled="locked" @click="datasetAction('activate', activation.id)">Activate and restart Tomcat</button><button type="button" class="rounded border px-3 py-2" @click="activationId = ''">Cancel</button></div>
    </div>
    <details class="border-t pt-4 text-sm" open><summary class="font-medium">Data sample job history</summary><div class="mt-2 max-h-60 overflow-auto"><button v-for="j in overview?.jobs" :key="j.run_id" type="button" class="block w-full border-b p-2 text-left" @click="viewJob(j.run_id)">{{ new Date(j.created_at).toLocaleString() }} · {{ j.action }} · {{ j.status }} {{ j.step ? `· ${j.step}` : '' }}</button></div></details>
    <div v-if="selectedJob" class="space-y-2"><p class="text-sm font-medium">{{ selectedJob.action }} — {{ selectedJob.status }}</p><p v-if="selectedJob.error" role="alert" class="text-sm text-red-800">{{ selectedJob.error.message }} ({{ selectedJob.error.code }})</p><pre class="max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-neutral-900 p-3 text-xs text-neutral-100">{{ selectedJob.log || 'Waiting for host progress…' }}</pre></div>
  </section>
</template>

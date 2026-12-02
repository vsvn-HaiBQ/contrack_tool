<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type { Environment } from "./api";
import { samplesApi } from "./sampleApi";
import type { SampleJob, SamplesOverview } from "./sampleApi";

const props = defineProps<{ environment: Environment | null; busy: boolean }>();
const emit = defineEmits<{ updated: [] }>();
const overview = ref<SamplesOverview | null>(null);
const error = ref("");
const sending = ref(false);
const profileId = ref("");
const scale = ref(100);
const seed = ref(1);
const previewJob = ref<SampleJob | null>(null);
const selectedJob = ref<SampleJob | null>(null);
const activationId = ref("");
const refreshing = ref(false);
let disposed = false;
let timer: ReturnType<typeof setTimeout> | undefined;
let selectionRevision = 0;
let lastFinishedJob = "";
const running = computed(() => Boolean(selectedJob.value && ["QUEUED", "RUNNING"].includes(selectedJob.value.status)) || (overview.value?.jobs.some(j => ["QUEUED", "RUNNING"].includes(j.status)) ?? false));
const locked = computed(() => sending.value || props.busy || Boolean(overview.value?.busy) || running.value);
const ready = computed(() => props.environment?.status === "RUNNING" && Boolean(overview.value?.ready));
const plan = computed(() => previewJob.value?.status === "SUCCESS" ? previewJob.value.result?.plan : undefined);
const canBuild = computed(() => ready.value && !locked.value && Boolean(plan.value && !plan.value.issues.length));
const activation = computed(() => overview.value?.datasets.find(d => d.id === activationId.value));
const profileTemplate = computed(() => JSON.stringify({ format_version: 1, name: "Customer profile", schema_version: props.environment?.schema_version || "5.2.0", tables: [{ schema: "public", name: "replace_with_table_name", rows: 1000, protected: false, columns: {}, indexes: [] }] }, null, 2));
const message = (e: unknown) => e instanceof Error ? e.message : "Sample request failed";

watch([profileId, scale, seed, () => props.environment?.database, () => props.environment?.war], () => {
  selectionRevision++;
  previewJob.value = null;
  activationId.value = "";
}, { flush: "sync" });

async function refresh() {
  if (refreshing.value || disposed) return;
  refreshing.value = true;
  try {
    const result = await samplesApi.overview();
    if (disposed) return;
    overview.value = result;
    if (!profileId.value && result.profiles.length) profileId.value = result.profiles[0].id;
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
  try {
    if (file.size > 1_000_000) throw new Error("Profile must be at most 1 MB.");
    const imported = await samplesApi.importProfile(JSON.parse(await file.text()));
    if (disposed) return;
    profileId.value = imported.id;
    await refresh();
  } catch (e) { if (!disposed) error.value = message(e); }
  finally { sending.value = false; input.value = ""; }
}

async function preview() {
  if (!ready.value || locked.value || !profileId.value || !(scale.value > 0 && scale.value <= 1000) || !Number.isInteger(seed.value)) return;
  sending.value = true;
  error.value = "";
  const revision = selectionRevision;
  try {
    const job = await samplesApi.preview(profileId.value, scale.value, seed.value);
    if (!disposed) {
      selectedJob.value = job;
      if (revision === selectionRevision) previewJob.value = job;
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
      <div><h2 class="text-lg font-semibold">Data samples</h2><p class="mt-1 text-sm text-neutral-500">Import statistics → Preview → Build staging DB → Validate → Activate dataset</p></div>
      <button type="button" class="rounded-lg border px-3 py-2 text-sm disabled:opacity-50" :disabled="refreshing" @click="refresh">Refresh samples</button>
    </div>
    <p v-if="!ready" class="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">A successful Switch Version with a RUNNING environment is required. Sample generation does not repair an uncertain deployment.</p>
    <p class="text-sm text-neutral-600">Build uses a separate snapshot of the current DB. The application keeps its current DB until Activate. Changes made after the snapshot are retained in the old DB and are not merged into the sample DB.</p>
    <p v-if="error" role="alert" class="rounded-lg bg-red-50 p-3 text-sm text-red-800">{{ error }}</p>
    <fieldset :disabled="!ready || locked" class="grid gap-4 disabled:opacity-60 md:grid-cols-4">
      <label class="space-y-2 text-sm"><span class="block font-medium">Import DB statistics (.json)</span><input type="file" accept=".json,application/json" @change="importFile" /></label>
      <label class="space-y-2 text-sm"><span class="block font-medium">Customer profile</span><select v-model="profileId" class="w-full rounded-lg border p-2"><option value="" disabled>Select a profile</option><option v-for="p in overview?.profiles" :key="p.id" :value="p.id">{{ p.profile.name }} — {{ p.profile.schema_version }}</option></select></label>
      <label class="space-y-2 text-sm"><span class="block font-medium">Target scale (%)</span><input v-model.number="scale" type="number" min="0.001" max="1000" step="any" class="w-full rounded-lg border p-2" /></label>
      <label class="space-y-2 text-sm"><span class="block font-medium">Random seed</span><input v-model.number="seed" type="number" min="0" max="2147483647" step="1" class="w-full rounded-lg border p-2" /></label>
    </fieldset>
    <p class="text-sm text-neutral-500">Imported row counts are total targets. Protected tables keep their current seed/configuration rows. Version 1 supports single-column primary keys and acyclic foreign keys; preview reports unsupported structures before build.</p>
    <details class="text-sm text-neutral-600"><summary>Profile JSON format</summary><p class="my-2">Replace the table name with the actual schema table. Optional column rules: constant, choice, sequence, text and uuid. Optional index definitions use name, columns, unique and method: btree. Unspecified non-key fields reuse a seed row.</p><pre class="max-h-64 overflow-auto rounded-lg bg-neutral-50 p-3 text-xs">{{ profileTemplate }}</pre></details>
    <div class="flex gap-3"><button type="button" class="rounded-lg border px-4 py-2 text-sm disabled:opacity-50" :disabled="!ready || locked || !profileId" @click="preview">Preview generation plan</button><button type="button" class="rounded-lg bg-[#3E6AE1] px-4 py-2 text-sm text-white disabled:opacity-50" :disabled="!canBuild" @click="build">Build Data Sample</button></div>
    <div v-if="previewJob?.error" role="alert" class="text-sm text-red-800">{{ previewJob.error.message }} ({{ previewJob.error.code }})</div>
    <div v-if="plan" class="space-y-3">
      <p class="text-sm font-medium">Additional rows: {{ plan.additional_rows.toLocaleString() }}</p>
      <p class="text-sm text-neutral-500">Estimated table/index growth: {{ plan.estimated_growth_bytes == null ? 'unknown for empty tables' : `${(plan.estimated_growth_bytes / 1048576).toFixed(1)} MiB` }}. Staging DB, dump snapshots, WAL and index-build workspace require additional storage.</p>
      <div class="overflow-x-auto"><table class="w-full text-left text-sm"><thead><tr class="border-b"><th class="p-2">Table</th><th>Existing</th><th>Target</th><th>Additional</th></tr></thead><tbody><tr v-for="t in plan.tables" :key="`${t.schema}.${t.name}`" class="border-b"><td class="p-2">{{ t.schema }}.{{ t.name }} {{ t.protected ? '(protected)' : '' }}</td><td>{{ t.existing.toLocaleString() }}</td><td>{{ t.target.toLocaleString() }}</td><td>{{ t.additional.toLocaleString() }}</td></tr></tbody></table></div>
      <ul v-if="plan.issues.length" role="alert" class="list-inside list-disc text-sm text-red-800"><li v-for="issue in plan.issues" :key="issue">{{ issue }}</li></ul>
      <details v-if="plan.warnings.length" class="text-sm text-amber-900"><summary>Generation assumptions and index notes</summary><ul class="mt-2 list-inside list-disc"><li v-for="warning in plan.warnings" :key="warning">{{ warning }}</li></ul></details>
    </div>
    <div class="space-y-2 border-t pt-4"><h3 class="font-medium">Datasets</h3>
      <p v-if="!overview?.datasets.length" class="text-sm text-neutral-500">No sample datasets built yet.</p>
      <div v-for="d in overview?.datasets" :key="d.id" class="flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 text-sm">
        <div><p class="font-medium">{{ d.plan.profile.name }} — {{ d.status === 'ACTIVE' && environment?.database !== d.database ? 'Previously activated' : d.status }}</p><p class="break-all text-neutral-500">{{ d.database }}</p><p v-if="d.published_baseline_id" class="text-emerald-800">Saved baseline: {{ d.published_baseline_id }}</p></div>
        <div class="flex flex-wrap gap-2"><button type="button" class="rounded border px-3 py-2 disabled:opacity-50" :disabled="!ready || locked || !['BUILT', 'VALIDATED'].includes(d.status)" @click="datasetAction('validate', d.id)">Validate</button><button type="button" class="rounded border px-3 py-2 disabled:opacity-50" :disabled="!ready || locked || d.status !== 'VALIDATED'" @click="activationId = d.id">Activate dataset</button><button type="button" class="rounded border px-3 py-2 disabled:opacity-50" :disabled="!ready || locked || !['VALIDATED', 'ACTIVE'].includes(d.status) || Boolean(d.published_baseline_id)" @click="datasetAction('publish', d.id)">Save validated snapshot as baseline</button></div>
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

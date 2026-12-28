<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { maskedDumpApi } from "./maskedDumpApi";
import type { MaskedEnvironment, MaskedJob, MaskedOverview, MaskedScope, RepositoryMode } from "./maskedDumpApi";

const overview = ref<MaskedOverview | null>(null);
const hostReady = ref(false);
const configurationError = ref("");
const requestError = ref("");
const refreshError = ref("");
const selected = ref<MaskedEnvironment | null>(null);
const selectedJob = ref<MaskedJob | null>(null);
const name = ref("");
const file = ref<File | null>(null);
const project = ref("");
const branches = ref<string[]>([]);
const warId = ref("");
const repositoryMode = ref<RepositoryMode>('preserve');
const submitting = ref(false);
const loading = ref(true);
const showImport = ref(true);
const offset = ref(0);
let timer: ReturnType<typeof setTimeout> | undefined;
let disposed = false;
let refreshing = false;
let detailRevision = 0;
const storageKey = "contrack.masked-environment";
const running = (job: MaskedJob | null) => Boolean(job && ["QUEUED", "RUNNING"].includes(job.status));
const busy = computed(() => submitting.value || Boolean(overview.value?.busy) || running(selectedJob.value));
const enabled = computed(() => Boolean(overview.value?.enabled && hostReady.value && !configurationError.value));
const disabledReason = computed(() => !overview.value ? "Đang đọc cấu hình…" : !overview.value.enabled
  ? "Environment Manager cần bật chế độ switch_version. Lịch sử đã lưu vẫn được giữ lại."
  : configurationError.value || (!hostReady.value ? "Chưa kiểm tra được cấu hình host. Bấm Kiểm tra lại cấu hình." : ""));
const projects = computed(() => [...new Map((selected.value?.inventory?.scopes ?? []).map(s => [s.project_id, s.project_name ?? s.project_id])).entries()]);
const availableBranches = computed(() => selected.value?.inventory?.scopes.filter(s => s.project_id === project.value) ?? []);
const scopes = computed<MaskedScope[]>(() => availableBranches.value.filter(s => branches.value.includes(s.branch_uuid))
  .map(s => ({ project_id: s.project_id, branch_uuid: s.branch_uuid })));
function scopeIdentity(items: MaskedScope[]) { return JSON.stringify(items.map(s => [s.project_id, s.branch_uuid]).sort()); }
const planMatches = computed(() => Boolean(selected.value?.plan && scopeIdentity(selected.value.plan.scopes) === scopeIdentity(scopes.value)
  && (selected.value.plan.repository_mode ?? 'preserve') === repositoryMode.value));
const canPlan = computed(() => Boolean(selected.value && !selected.value.build_started && scopes.value.length > 0 && scopes.value.length <= 20
  && ["ANALYZED", "PLANNED", "BLOCKED", "BUILD_FAILED"].includes(selected.value.status)));
const compatibleWars = computed(() => overview.value?.wars.filter(w => !selected.value?.schema_version || w.schema === selected.value.schema_version) ?? []);
const canPrepare = computed(() => Boolean(selected.value && planMatches.value && !selected.value.plan?.issues.length
  && selected.value.plan_job_id && ["PLANNED", "BUILD_FAILED"].includes(selected.value.status)
  && !["MASKED_PLAN_CHANGED", "MASKED_REPOSITORY_CONFLICT", "MASKED_DATABASE_CHANGED"].includes(selected.value.last_error?.code ?? "")
  && compatibleWars.value.some(w => w.id === warId.value)));
const stage = computed(() => !selected.value?.inventory ? 1 : ["BUILDING", "BUILD_FAILED", "READY", "ACTIVE", "UNCERTAIN"].includes(selected.value.status) ? 3 : 2);
const steps = ["Nhập DB", "Kế hoạch tái tạo", "Tạo và kích hoạt"];
const labels: Record<string, string> = {
  IMPORTED: "Chờ phân tích", ANALYZED: "Đã phân tích", PLANNED: "Kế hoạch hợp lệ", BLOCKED: "Cần xử lý kế hoạch",
  BUILDING: "Đang tạo", BUILD_FAILED: "Tạo thất bại", READY: "Sẵn sàng", ACTIVE: "Đã kích hoạt", FAILED: "Thất bại", UNCERTAIN: "Cần kiểm tra khôi phục",
  QUEUED: "Đang chờ", RUNNING: "Đang xử lý", SUCCESS: "Hoàn thành", INTERRUPTED: "Gián đoạn", PASSED: "Đạt",
};
const actionNames: Record<string, string> = { analyze: "Đọc và phân tích", plan: "Kiểm tra kế hoạch", prepare: "Tạo môi trường", activate: "Kích hoạt", rollback: "Quay lại môi trường trước" };
function message(cause: unknown) { return cause instanceof Error ? cause.message : "Yêu cầu thất bại"; }
function date(value?: string) { return value ? new Date(value).toLocaleString() : "—"; }
function size(value: number) { return `${(value / 1024 ** 2).toLocaleString(undefined, { maximumFractionDigits: 1 })} MB`; }
function remember(id: string) { try { localStorage.setItem(storageKey, id); } catch { /* Private browsing still supports this session. */ } }
function remembered() { try { return localStorage.getItem(storageKey) || ""; } catch { return ""; } }
function projectChanged() { branches.value = availableBranches.value[0] ? [availableBranches.value[0].branch_uuid] : []; }
function initializeScope(environment: MaskedEnvironment) {
  repositoryMode.value = environment.plan?.repository_mode ?? 'preserve';
  const prior = environment.plan?.scopes;
  project.value = prior?.[0]?.project_id || environment.inventory?.scopes[0]?.project_id || "";
  branches.value = prior?.filter(s => s.project_id === project.value).map(s => s.branch_uuid) || [];
  if (!branches.value.length) projectChanged();
  warId.value = environment.war?.id || (environment.schema_version && compatibleWars.value.length === 1 ? compatibleWars.value[0].id : "");
}

async function view(id: string) {
  const revision = ++detailRevision;
  try {
    const environment = await maskedDumpApi.environment(id);
    if (disposed || revision !== detailRevision) return;
    selected.value = environment;
    selectedJob.value = environment.job ?? null;
    showImport.value = false;
    initializeScope(environment);
    remember(id);
  } catch (cause) { if (!disposed && revision === detailRevision) requestError.value = message(cause); }
}

async function refresh(checkHost = false) {
  if (disposed || refreshing) return;
  refreshing = true;
  const revision = detailRevision;
  try {
    const result = await maskedDumpApi.overview(offset.value, checkHost);
    if (disposed) return;
    overview.value = result;
    refreshError.value = "";
    if (checkHost) {
      configurationError.value = result.configuration_error || "";
      hostReady.value = Boolean(result.host?.enabled);
    }
    if (selected.value && revision === detailRevision) {
      const id = selected.value.id;
      const jobId = selectedJob.value?.run_id;
      const [environment, job] = await Promise.all([
        maskedDumpApi.environment(id), jobId ? maskedDumpApi.job(jobId) : Promise.resolve(null),
      ]);
      if (disposed || revision !== detailRevision) return;
      selected.value = environment;
      // Keep a newly queued job while the host has not yet updated environment.last_job_id.
      selectedJob.value = job && (running(job) || !environment.job || job.created_at >= environment.job.created_at) ? job : environment.job ?? job;
      if (!project.value && environment.inventory) initializeScope(environment);
    }
  } catch (cause) { if (!disposed) refreshError.value = message(cause); }
  finally { loading.value = false; refreshing = false; }
}

async function poll() {
  await refresh();
  if (!disposed) timer = setTimeout(() => void poll(), overview.value?.busy ? 2500 : 7000);
}

function chooseFile(event: Event) {
  const input = event.target as HTMLInputElement;
  file.value = input.files?.[0] ?? null;
  requestError.value = "";
  if (file.value && !name.value) name.value = file.value.name.replace(/\.dump$/i, "").slice(0, 100);
}

async function importDump() {
  if (busy.value || !enabled.value || !file.value || !name.value.trim()) return;
  requestError.value = "";
  if (!/\.dump$/i.test(file.value.name)) { requestError.value = "Chọn file PostgreSQL custom .dump."; return; }
  if (file.value.size > (overview.value?.max_upload_bytes ?? 0)) { requestError.value = "File vượt giới hạn upload hiển thị bên dưới."; return; }
  submitting.value = true;
  try {
    const job = await maskedDumpApi.import(file.value, name.value.trim());
    ++detailRevision;
    selectedJob.value = job;
    remember(job.environment_id);
    selected.value = await maskedDumpApi.environment(job.environment_id);
    showImport.value = false;
    project.value = ""; branches.value = []; warId.value = ""; repositoryMode.value = 'preserve';
    if (selected.value.inventory) initializeScope(selected.value);
    offset.value = 0;
  } catch (cause) { requestError.value = message(cause); }
  finally { submitting.value = false; await refresh(); }
}

async function act(action: "plan" | "prepare" | "activate" | "rollback") {
  const environment = selected.value;
  if (!environment || busy.value || !enabled.value) return;
  if ((action === "plan" && !canPlan.value) || (action === "prepare" && !canPrepare.value)
      || (action === "activate" && (!["READY", "ACTIVE"].includes(environment.status) || environment.is_active)) || (action === "rollback" && !environment.is_active)) return;
  submitting.value = true;
  requestError.value = "";
  try {
    selectedJob.value = action === "plan" ? await maskedDumpApi.plan(environment.id, scopes.value, repositoryMode.value)
      : action === "prepare" ? await maskedDumpApi.prepare(environment.id, environment.plan_job_id!, warId.value)
      : action === "activate" ? await maskedDumpApi.activate(environment.id) : await maskedDumpApi.rollback(environment.id);
  } catch (cause) { requestError.value = message(cause); }
  finally { submitting.value = false; await refresh(); }
}

function newEnvironment() {
  if (busy.value) return;
  ++detailRevision;
  selected.value = null; selectedJob.value = null; showImport.value = true;
  requestError.value = ""; project.value = ""; branches.value = []; warId.value = ""; repositoryMode.value = 'preserve';
  name.value = ""; file.value = null; remember("");
}
async function page(next: number) { offset.value = next; await refresh(); }

onMounted(async () => {
  await refresh(true);
  const id = remembered();
  if (/^\d{8}T\d{6}-[a-f0-9]{12}$/.test(id)) await view(id);
  else {
    const active = overview.value?.jobs.find(job => running(job));
    if (active) await view(active.environment_id);
  }
  if (!disposed) timer = setTimeout(() => void poll(), 2500);
});
onBeforeUnmount(() => { disposed = true; ++detailRevision; if (timer) clearTimeout(timer); });
</script>

<template>
  <main class="mx-auto w-full max-w-7xl space-y-5 p-4 sm:p-6">
    <nav aria-label="Luồng tái tạo ConTrack" class="flex flex-wrap gap-2 text-sm">
      <RouterLink :to="{ name: 'contrack-environments' }" class="rounded-lg border px-4 py-2">Từ collection / DB sample</RouterLink>
      <span aria-current="page" class="rounded-lg bg-blue-600 px-4 py-2 text-white">Từ DB đã masking</span>
    </nav>
    <header class="flex flex-wrap items-start justify-between gap-3">
      <div><h1 class="text-2xl font-semibold">Tái tạo từ DB đã masking</h1><p class="mt-1 text-sm text-neutral-600">Restore DB khách hàng và tạo repository demo tương ứng. Môi trường đang chạy được giữ đến khi bạn kích hoạt.</p></div>
      <button class="rounded-lg border px-4 py-2 text-sm disabled:opacity-50" :disabled="submitting" @click="refresh(true)">Kiểm tra lại cấu hình</button>
    </header>
    <p v-if="disabledReason" role="status" class="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">{{ disabledReason }}</p>
    <p v-if="overview?.catalog_error" role="alert" class="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">Không đọc được catalog WAR: {{ overview.catalog_error }}. Lịch sử môi trường vẫn được giữ lại.</p>
    <p v-if="refreshError" role="alert" class="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm">Không cập nhật được trạng thái: {{ refreshError }}. Thông tin đã tải vẫn được giữ lại.</p>
    <p v-if="requestError" role="alert" class="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{{ requestError }}</p>
    <p v-if="busy" role="status" class="rounded-xl border border-blue-200 bg-blue-50 p-4 text-sm">{{ submitting ? 'Đang gửi yêu cầu / tải file…' : 'Có thao tác môi trường đang chạy. Bạn có thể xem tiến trình và lịch sử bên dưới.' }}</p>
    <ol class="grid grid-cols-3 gap-2 text-sm" aria-label="Các bước"><li v-for="(step, index) in steps" :key="step" class="rounded-xl border p-3" :class="stage === index + 1 ? 'border-blue-500 bg-blue-50 font-semibold' : 'border-neutral-200'">{{ index + 1 }}. {{ step }}</li></ol>

    <section v-if="showImport" class="rounded-2xl border border-neutral-200 bg-white p-5">
      <h2 class="text-lg font-semibold">Nhập database</h2>
      <form class="mt-4 space-y-4" @submit.prevent="importDump">
        <fieldset :disabled="busy || !enabled" class="space-y-4 disabled:opacity-60">
          <label class="block space-y-2 text-sm"><span>Tên môi trường</span><input v-model="name" maxlength="100" required class="w-full rounded-lg border px-3 py-2.5" placeholder="Customer A — kiểm thử lỗi mở project" /></label>
          <label class="block space-y-2 text-sm"><span>Database đã masking (.dump)</span><input type="file" accept=".dump" required class="block w-full rounded-lg border p-3" @change="chooseFile" /></label>
          <p class="text-xs text-neutral-500">PostgreSQL custom archive có schema và data. Giới hạn {{ size(overview?.max_upload_bytes ?? 0) }}. Không nhận H2 hoặc SQL text.</p>
          <p class="rounded-lg bg-blue-50 p-3 text-sm">Repository dùng nội dung file demo hợp lệ; không khôi phục tài liệu gốc. Dữ liệu và liên kết trong dump được giữ lại. Thông tin kết nối khách hàng sẽ được thay bằng địa chỉ demo.</p>
          <button type="submit" :disabled="!file || !name.trim()" class="rounded-lg bg-blue-600 px-4 py-2.5 font-medium text-white disabled:opacity-50">Đọc và phân tích</button>
        </fieldset>
      </form>
    </section>

    <section v-if="selected" class="space-y-4 rounded-2xl border border-neutral-200 bg-white p-5">
      <div class="flex flex-wrap items-center justify-between gap-2"><h2 class="text-lg font-semibold">{{ selected.name }}</h2><span class="rounded-full bg-neutral-100 px-3 py-1 text-xs">{{ selected.is_active ? 'Đang sử dụng' : labels[selected.status] ?? selected.status }}</span></div>
      <p class="break-all text-xs text-neutral-500">{{ selected.filename }} · {{ size(selected.bytes) }} · {{ selected.database }}</p>
      <dl v-if="selected.summary" class="grid grid-cols-2 gap-3 text-sm md:grid-cols-4"><div><dt>Project</dt><dd class="font-semibold">{{ selected.summary.projects }}</dd></div><div><dt>Branch</dt><dd class="font-semibold">{{ selected.summary.branches }}</dd></div><div><dt>Repository</dt><dd class="font-semibold">{{ selected.summary.repositories }}</dd></div><div><dt>File trong DB</dt><dd class="font-semibold">{{ selected.summary.files.toLocaleString() }}</dd></div></dl>
      <p v-if="selected.postgres?.source_version" class="text-xs text-neutral-500">PostgreSQL nguồn: {{ selected.postgres.source_version }} · Bản restore: {{ selected.postgres.postgres_major }}</p>
      <div v-if="selected.inventory && !['READY', 'ACTIVE', 'UNCERTAIN'].includes(selected.status)" class="space-y-4">
        <p v-if="!selected.inventory.scopes.length" role="alert" class="rounded-lg bg-amber-50 p-3 text-sm">DB không có branch hoạt động để chuẩn bị demo. Kiểm tra dữ liệu project/branch trong dump.</p>
        <fieldset :disabled="busy || !enabled || selected.build_started" class="grid gap-4 disabled:opacity-60 md:grid-cols-2">
          <label class="space-y-2 text-sm"><span>Project cần demo</span><select v-model="project" class="w-full rounded-lg border p-2.5" @change="projectChanged"><option v-for="[id, title] in projects" :key="id" :value="id">{{ title }} ({{ id }})</option></select></label>
          <div class="space-y-2 text-sm"><span>Branch cần demo (tối đa 20)</span><div class="max-h-40 space-y-2 overflow-auto rounded-lg border p-3"><label v-for="branch in availableBranches" :key="branch.branch_uuid" class="flex items-start gap-2"><input v-model="branches" type="checkbox" :value="branch.branch_uuid" :disabled="!branches.includes(branch.branch_uuid) && branches.length >= 20" class="mt-1" /><span class="break-all">{{ branch.branch_name || branch.branch_uuid }}</span></label></div></div>
        </fieldset>
        <p class="text-xs text-neutral-600">Toàn bộ DB được giữ lại. Chỉ project/branch đã chọn được chuẩn bị file repository; các phạm vi khác chưa sẵn sàng demo.</p>
        <label class="block space-y-2 text-sm"><span>Cách tái tạo repository</span><select v-model="repositoryMode" :disabled="busy || !enabled || selected.build_started" class="w-full rounded-lg border p-2.5 disabled:opacity-60"><option value="preserve">Giữ loại nguồn — hiện hỗ trợ Subversion</option><option value="github_to_svn">GitHub → SVN demo trong DB tạm</option></select></label>
        <p v-if="repositoryMode === 'github_to_svn'" class="rounded-lg bg-amber-50 p-3 text-sm">Các repo GitHub được chọn sẽ chuyển sang SVN demo trong DB tạm. UUID và dữ liệu nghiệp vụ được giữ lại; branch/ref chuyển thành thư mục SVN, revision dùng repo demo. Lịch sử commit/tag Git không được tái tạo. Xem mapping trước khi tạo và dùng working copy mới trên client.</p>
        <label class="block space-y-2 text-sm"><span>Phiên bản ứng dụng (WAR)</span><select v-model="warId" :disabled="busy || !enabled || selected.build_started" class="w-full rounded-lg border p-2.5 disabled:opacity-60"><option value="" disabled>Chọn WAR tương thích</option><option v-for="war in compatibleWars" :key="war.id" :value="war.id">{{ war.name }} — schema {{ war.schema }}</option></select></label>
        <p v-if="!selected.schema_version" class="rounded-lg bg-amber-50 p-3 text-sm">DB chưa cung cấp kết quả truy vấn phiên bản schema. Chọn đúng WAR theo phiên bản DB đã masking; tool sẽ kiểm tra ứng dụng khi kích hoạt.</p>
        <p v-if="!compatibleWars.length" class="text-sm text-red-800">Chưa có WAR tương thích trong catalog. Quản trị viên cần bổ sung WAR trước khi tạo môi trường.</p>
        <p v-if="!scopes.length" class="text-sm text-amber-800">Chọn ít nhất một branch để xem kế hoạch.</p>
        <button v-if="!planMatches" :disabled="busy || !enabled || !canPlan" class="rounded-lg bg-blue-600 px-4 py-2.5 font-medium text-white disabled:opacity-50" @click="act('plan')">Xem kế hoạch tái tạo</button>
        <div v-if="planMatches && selected.plan" class="space-y-3 border-t border-neutral-100 pt-4">
          <h3 class="font-semibold">Kế hoạch tái tạo</h3>
          <p class="text-sm">{{ selected.plan.summary.repositories }} repository · {{ selected.plan.summary.physical_files }} file vật lý / {{ selected.plan.summary.file_records }} bản ghi file · {{ selected.plan.summary.timestamp_repairs }} timestamp cần bổ sung.</p>
          <p v-if="selected.plan.summary.converted_repositories" class="rounded-lg bg-blue-50 p-3 text-sm font-medium">{{ selected.plan.summary.converted_repositories }} repository: GitHub → Subversion. Thay đổi sẽ được áp dụng vào DB tạm khi bấm Tạo môi trường.</p>
          <div v-if="selected.plan.issues.length" role="alert" class="rounded-xl bg-red-50 p-4 text-sm text-red-800"><p class="font-semibold">Cần xử lý trước khi tạo</p><ul class="mt-2 list-disc space-y-1 pl-5"><li v-for="issue in selected.plan.issues" :key="issue">{{ issue }}</li></ul></div>
          <details class="rounded-lg bg-amber-50 p-3 text-sm"><summary class="cursor-pointer font-medium">Phạm vi và giới hạn</summary><ul class="mt-2 list-disc space-y-1 pl-5"><li v-for="warning in selected.plan.warnings" :key="warning">{{ warning }}</li></ul></details>
          <div class="overflow-x-auto"><table class="w-full text-left text-sm"><thead><tr class="border-b"><th class="p-2">Repository</th><th class="p-2">Loại nguồn → đích</th><th class="p-2">Phạm vi</th><th class="p-2">URL demo</th></tr></thead><tbody><tr v-for="repo in selected.plan.repositories" :key="repo.key" class="border-b"><td class="p-2">{{ repo.repo_name }}</td><td class="p-2">{{ repo.source_type || repo.repository || 'Chưa xác định' }}<template v-if="repo.converted && repo.selected"> → {{ repo.target_type }}</template></td><td class="p-2">{{ repo.selected ? 'Được chuẩn bị' : 'Chưa chuẩn bị' }}</td><td class="max-w-md break-all p-2">{{ repo.selected ? repo.target_url : 'Địa chỉ .invalid để ngăn kết nối repository khách hàng' }}</td></tr></tbody></table></div>
          <div v-if="selected.plan.bindings?.length" class="overflow-x-auto"><table class="w-full text-left text-sm"><thead><tr class="border-b"><th class="p-2">Project / Branch</th><th class="p-2">Repository</th><th class="p-2">Branch/ref nguồn</th><th class="p-2">Thư mục SVN đích</th></tr></thead><tbody><tr v-for="binding in selected.plan.bindings" :key="JSON.stringify([binding.repository_key, binding.project_id, binding.branch_uuid])" class="border-b"><td class="break-all p-2">{{ binding.project_id }} / {{ binding.branch_uuid }}</td><td class="p-2">{{ selected.plan.repositories.find(repo => repo.key === binding.repository_key)?.repo_name || binding.repository_key }}</td><td class="break-all p-2">{{ binding.source_path || '/' }}</td><td class="break-all p-2">{{ binding.path || '/' }}</td></tr></tbody></table></div>
          <details class="text-sm"><summary class="cursor-pointer">Xem mapping file (tối đa {{ selected.plan.file_preview_limit }} dòng)</summary><div class="mt-2 max-h-64 overflow-auto"><table class="w-full text-left"><thead><tr><th class="p-2">Repository</th><th class="p-2">Đường dẫn vật lý</th><th class="p-2">File UUID</th></tr></thead><tbody><tr v-for="row in selected.plan.files" :key="row.repository_key + row.path" class="border-t"><td class="p-2">{{ row.repository_key }}</td><td class="break-all p-2">{{ row.path }}</td><td class="break-all p-2">{{ row.file_uuid }}</td></tr></tbody></table></div></details>
          <button v-if="!selected.plan.issues.length" :disabled="busy || !enabled || !canPrepare" class="rounded-lg bg-blue-600 px-4 py-2.5 font-medium text-white disabled:opacity-50" @click="act('prepare')">{{ selected.status === 'BUILD_FAILED' ? 'Thử lại tạo môi trường' : 'Tạo môi trường' }}</button>
          <button v-else :disabled="busy || !enabled || !canPlan" class="rounded-lg border px-4 py-2 disabled:opacity-50" @click="act('plan')">Kiểm tra lại kế hoạch</button>
        </div>
      </div>
      <div v-if="['READY', 'ACTIVE'].includes(selected.status)" class="space-y-3 rounded-xl bg-emerald-50 p-4 text-sm">
        <h3 class="font-semibold">{{ selected.is_active ? 'Môi trường đang sử dụng' : 'Đã tạo và kiểm tra DB + repository' }}</h3>
        <p>Dữ liệu DB đã restore; repository chứa file demo. Kiểm thử đăng nhập, mở/refresh project, mở file và parse/nhảy tới element trên ConTrack client: <strong>chưa được xác nhận tự động</strong>.</p>
        <p v-if="selected.plan?.summary.converted_repositories">Đã chuyển {{ selected.plan.summary.converted_repositories }} repo GitHub sang SVN demo trong DB tạm. Tag/user_tag/tree snapshot và UUID được giữ lại; dùng working copy mới để client nhận cấu hình và đường dẫn mới.</p>
        <p>Dùng tài khoản ứng dụng còn hợp lệ trong DB masking. Tài khoản SVN để mở/commit file được cấu hình riêng cho repository demo; mặc định tool tạo user demo.</p>
        <p v-if="selected.application_url"><a :href="selected.application_url" target="_blank" rel="noopener noreferrer" class="underline">Mở ứng dụng</a></p>
        <p v-if="!selected.is_active">Kích hoạt sẽ kiểm tra lại mapping, chuyển WAR, DB và repository, đồng thời khởi động lại Tomcat dùng chung.</p>
        <button v-if="!selected.is_active" :disabled="busy || !enabled" class="rounded-lg bg-blue-600 px-4 py-2.5 font-medium text-white disabled:opacity-50" @click="act('activate')">Kích hoạt môi trường</button>
        <button v-if="selected.is_active" :disabled="busy || !enabled" class="rounded-lg border border-neutral-300 bg-white px-4 py-2.5 disabled:opacity-50" @click="act('rollback')">Quay lại môi trường trước</button>
      </div>
      <p v-if="selected.status === 'UNCERTAIN'" role="alert" class="rounded-xl bg-red-50 p-4 text-sm text-red-800">Trạng thái khôi phục chưa xác định. Quản trị viên cần kiểm tra Tomcat và backup của job trước khi thực hiện thao tác khác.</p>
      <p v-if="selected.last_error && selectedJob?.status !== 'FAILED'" role="alert" class="rounded-xl bg-red-50 p-4 text-sm text-red-800">Lỗi gần nhất: {{ selected.last_error.message }} ({{ selected.last_error.code }})</p>
    </section>

    <section v-if="selectedJob" class="space-y-3 rounded-2xl border border-neutral-200 bg-white p-5" aria-live="polite">
      <h2 class="text-lg font-semibold">{{ actionNames[selectedJob.action] ?? selectedJob.action }} — {{ labels[selectedJob.status] ?? selectedJob.status }}</h2>
      <p class="break-all text-xs text-neutral-500">{{ selectedJob.run_id }} · {{ date(selectedJob.created_at) }}<template v-if="selectedJob.step"> · Bước: {{ selectedJob.step }}</template></p>
      <p v-if="selectedJob.error" role="alert" class="rounded-xl bg-red-50 p-4 text-sm text-red-800">{{ selectedJob.error.message }} ({{ selectedJob.error.code }})</p>
      <dl v-if="selectedJob.error?.restore" class="grid gap-2 rounded-xl bg-red-50 p-4 text-sm text-red-900 sm:grid-cols-2">
        <div><dt>Chẩn đoán restore</dt><dd class="font-medium">{{ selectedJob.error.restore.category }}</dd></div>
        <div v-if="selectedJob.error.restore.table"><dt>Bảng</dt><dd>{{ selectedJob.error.restore.table }}</dd></div>
        <div v-if="selectedJob.error.restore.column"><dt>Cột</dt><dd>{{ selectedJob.error.restore.column }}</dd></div>
        <div v-if="selectedJob.error.restore.constraint"><dt>Ràng buộc</dt><dd class="break-all">{{ selectedJob.error.restore.constraint }}</dd></div>
        <div v-if="selectedJob.error.restore.extension"><dt>Extension cần cài</dt><dd>{{ selectedJob.error.restore.extension }}</dd></div>
        <div v-if="selectedJob.error.restore.role"><dt>Role được dump tham chiếu</dt><dd>{{ selectedJob.error.restore.role }}</dd></div>
        <div class="sm:col-span-2"><dt>Log riêng cho quản trị viên</dt><dd class="break-all">runs/masked-dumps/{{ selectedJob.environment_id }}/{{ selectedJob.error.restore.private_log }}</dd></div>
      </dl>
      <p v-else-if="selectedJob.error?.exception_type" class="text-xs text-neutral-600">Loại lỗi: {{ selectedJob.error.exception_type }}<template v-if="selectedJob.error.os_error"> · {{ selectedJob.error.os_error }}</template><template v-if="selectedJob.error.timeout_seconds"> · timeout {{ selectedJob.error.timeout_seconds }} giây</template></p>
      <dl v-if="selectedJob.error?.svn" class="grid gap-2 rounded-xl bg-red-50 p-4 text-sm text-red-900 sm:grid-cols-2">
        <div><dt>Chẩn đoán SVN</dt><dd class="font-medium">{{ selectedJob.error.svn.category }}</dd></div>
        <div><dt>Thao tác lỗi</dt><dd>{{ selectedJob.error.svn.tool }} {{ selectedJob.error.svn.operation }} · {{ selectedJob.error.svn.access === 'network' ? 'URL SVN demo' : 'Repository/file trên host' }}</dd></div>
        <div v-if="selectedJob.error.svn.stage"><dt>Bước lỗi</dt><dd>{{ selectedJob.error.svn.stage }}</dd></div>
        <div v-if="selectedJob.error.svn.svn_codes.length"><dt>Mã SVN</dt><dd>{{ selectedJob.error.svn.svn_codes.join(', ') }}</dd></div>
        <div v-if="selectedJob.error.svn.private_log" class="sm:col-span-2"><dt>Log riêng cho quản trị viên</dt><dd class="break-all">runs/masked-dumps/{{ selectedJob.run_id }}/{{ selectedJob.error.svn.private_log }}</dd></div>
      </dl>
      <p v-if="['FAILED', 'INTERRUPTED'].includes(selectedJob.status)" class="text-sm">Lỗi và tài nguyên tạm được giữ lại. Với lỗi phân tích dump hoặc thay đổi DB/kế hoạch sau khi đã bắt đầu tạo, nhập dump thành môi trường mới. Với lỗi dịch vụ SVN tạm thời, khôi phục dịch vụ tại URL đã chọn rồi thử lại bước tạo.</p>
      <details :open="running(selectedJob) || selectedJob.status === 'FAILED'"><summary class="cursor-pointer text-sm font-medium">Log xử lý</summary><pre class="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-xl bg-neutral-900 p-4 text-xs leading-6 text-neutral-100">{{ selectedJob.log || 'Đang chờ log đầu tiên…' }}</pre></details>
    </section>

    <section class="space-y-3 rounded-2xl border border-neutral-200 bg-white p-5">
      <div class="flex flex-wrap items-center justify-between gap-2"><h2 class="text-lg font-semibold">Môi trường đã nhập</h2><button :disabled="busy" class="rounded-lg border px-4 py-2 text-sm disabled:opacity-50" @click="newEnvironment">Tạo môi trường mới</button></div>
      <p v-if="loading" role="status" class="text-sm">Đang tải lịch sử…</p>
      <div class="overflow-x-auto"><table class="w-full text-left text-sm"><thead><tr class="border-b"><th class="p-2">No.</th><th class="p-2">Tên</th><th class="p-2">Phiên bản</th><th class="p-2">Thời gian tạo</th><th class="p-2">Kiểm tra gần nhất</th><th class="p-2">Trạng thái</th></tr></thead><tbody><tr v-for="(item, index) in overview?.items ?? []" :key="item.id" class="border-b"><td class="p-2">{{ offset + index + 1 }}</td><td class="p-2"><button class="text-blue-700 underline" @click="view(item.id)">{{ item.name }}</button></td><td class="p-2">{{ item.schema_version || item.war?.schema || 'Chưa xác định' }}</td><td class="whitespace-nowrap p-2">{{ date(item.built_at || item.created_at) }}</td><td class="p-2">{{ item.latest_validation ? `${labels[item.latest_validation.status] ?? item.latest_validation.status} · ${date(item.latest_validation.checked_at)}` : 'Chưa kiểm tra' }}</td><td class="p-2">{{ item.is_active ? 'Đang sử dụng' : labels[item.status] ?? item.status }}</td></tr></tbody></table></div>
      <p v-if="overview && !overview.total" class="text-sm text-neutral-500">Chưa nhập môi trường từ DB masking.</p>
      <div v-if="overview && overview.total > 5" class="flex items-center justify-end gap-3 text-sm"><button :disabled="offset === 0" class="disabled:opacity-40" @click="page(Math.max(0, offset - 5))">Trước</button><span>{{ offset + 1 }}–{{ Math.min(offset + 5, overview.total) }} / {{ overview.total }}</span><button :disabled="offset + 5 >= overview.total" class="disabled:opacity-40" @click="page(offset + 5)">Sau</button></div>
    </section>
  </main>
</template>

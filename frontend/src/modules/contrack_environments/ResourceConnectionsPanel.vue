<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { resourceApi } from "./resourceApi";
import type { ResourceDraft, ResourceKind, ResourceReport, ResourceState } from "./resourceApi";

const resources: Array<{ key: ResourceKind; title: string; description: string }> = [
  { key: "server", title: "Server ConTrack", description: "Đọc cấu hình Tomcat, cổng kết nối và ứng dụng đang có." },
  { key: "database", title: "Database", description: "Đọc thông tin PostgreSQL, danh sách DB và thống kê bảng." },
  { key: "repository", title: "Repository", description: "Đọc thư mục repo và nhận diện Git, SVN hoặc thư mục dữ liệu." },
];
const empty = (): ResourceDraft => ({ location: "same_machine", endpoint: "", database: "", token: "", clear_token: false });
const state = ref<ResourceState | null>(null);
const drafts = reactive<Record<ResourceKind, ResourceDraft>>({ server: empty(), database: empty(), repository: empty() });
const reports = reactive<Record<ResourceKind, ResourceReport | null>>({ server: null, database: null, repository: null });
const errors = reactive<Record<ResourceKind, string>>({ server: "", database: "", repository: "" });
const notices = reactive<Record<ResourceKind, string>>({ server: "", database: "", repository: "" });
const busy = reactive<Record<ResourceKind, boolean>>({ server: false, database: false, repository: false });
const loading = ref(false);
const loadError = ref("");
const dirty = computed(() => Object.fromEntries(resources.map(({ key }) => {
  const current = state.value?.connections[key];
  const draft = drafts[key];
  return [key, Boolean(current && (draft.location !== current.location || draft.endpoint !== current.endpoint ||
    draft.database !== current.database || draft.token || draft.clear_token))];
})) as Record<ResourceKind, boolean>);
let disposed = false;
let generation = 0;
const message = (e: unknown) => e instanceof Error ? e.message : "Không thể thực hiện yêu cầu.";
const locationName = (value: string) => value === "same_machine" ? "Cùng máy với Tool" : "Trên máy khác";

for (const { key } of resources) {
  watch(() => drafts[key].location, () => {
    drafts[key].endpoint = "";
    drafts[key].token = "";
    drafts[key].clear_token = false;
  }, { flush: "sync" });
  watch(() => drafts[key], () => { reports[key] = null; notices[key] = ""; }, { deep: true, flush: "sync" });
}

function apply(result: ResourceState, kind?: ResourceKind) {
  state.value = result;
  for (const { key } of resources) {
    if (kind && key !== kind) continue;
    const source = result.connections[key];
    Object.assign(drafts[key], { location: source.location, endpoint: source.endpoint, database: source.database, token: "", clear_token: false });
    reports[key] = result.reports[key];
  }
}

async function reload() {
  if (loading.value || resources.some(r => busy[r.key])) return;
  loading.value = true;
  const request = ++generation;
  try {
    const result = await resourceApi.get();
    if (!disposed && request === generation) { apply(result); loadError.value = ""; }
  } catch (e) { if (!disposed) loadError.value = message(e); }
  finally { loading.value = false; }
}

async function save(kind: ResourceKind) {
  if (!state.value?.editable || busy[kind] || loading.value || !dirty.value[kind]) return;
  busy[kind] = true; errors[kind] = ""; notices[kind] = "";
  const request = generation;
  try {
    const result = await resourceApi.save(kind, { ...drafts[kind] }, state.value.revision);
    if (!disposed && request === generation) {
      apply(result, kind); notices[kind] = "Đã lưu kết nối. Chưa thay đổi server, DB hoặc repo.";
    }
  } catch (e) { if (!disposed) errors[kind] = message(e); }
  finally { busy[kind] = false; }
}

async function collect(kind: ResourceKind) {
  if (!state.value || busy[kind] || loading.value || dirty.value[kind]) return;
  busy[kind] = true; errors[kind] = ""; notices[kind] = ""; reports[kind] = null;
  const request = generation;
  try {
    const report = await resourceApi.collect(kind, state.value.revision);
    if (!disposed && request === generation) reports[kind] = report;
  } catch (e) { if (!disposed) errors[kind] = message(e); }
  finally { busy[kind] = false; }
}

onMounted(() => void reload());
onBeforeUnmount(() => { disposed = true; ++generation; });
</script>

<template>
  <section class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div><h2 class="text-lg font-semibold">Server · Database · Repository</h2>
        <p class="mt-1 text-sm text-neutral-600">Chọn nơi thu thập thông tin cho từng tài nguyên. Tool tự nhận diện hệ điều hành.</p></div>
      <button type="button" class="rounded-lg border px-3 py-2 text-sm disabled:opacity-50" :disabled="loading || resources.some(r => busy[r.key])" @click="reload">Tải lại kết nối</button>
    </div>
    <p class="text-sm text-neutral-500">“Máy chạy Tool” là máy triển khai dịch vụ Tool, không phải máy mở trình duyệt. Các container trên cùng máy được tính là cùng máy.</p>
    <p v-if="loading" role="status" class="text-sm">Đang tải kết nối…</p>
    <p v-if="loadError" role="alert" class="rounded-lg bg-red-50 p-3 text-sm text-red-800">{{ loadError }}</p>
    <p v-if="state && !state.editable" class="text-sm text-neutral-500">Quản trị viên quản lý kết nối dùng chung. Bạn có thể thu thập thông tin từ kết nối đã lưu.</p>
    <div v-if="state" class="grid items-start gap-4 lg:grid-cols-3">
      <article v-for="resource in resources" :key="resource.key" class="space-y-4 rounded-2xl border border-neutral-200 bg-white p-5">
        <div><h3 class="font-semibold">{{ resource.title }}</h3><p class="mt-1 text-sm text-neutral-500">{{ resource.description }}</p></div>
        <fieldset :disabled="!state.editable || busy[resource.key] || loading" class="space-y-3 disabled:opacity-60">
          <label class="block space-y-1 text-sm"><span>Vị trí tài nguyên</span>
            <select v-model="drafts[resource.key].location" class="w-full rounded-lg border p-2">
              <option value="same_machine">Cùng máy với Tool</option><option value="other_machine">Trên máy khác</option>
            </select>
          </label>
          <template v-if="drafts[resource.key].location === 'other_machine'">
            <label class="block space-y-1 text-sm"><span>Địa chỉ bộ kết nối trên máy khác</span><input v-model.trim="drafts[resource.key].endpoint" type="url" placeholder="https://may-chu:3220" class="w-full rounded-lg border p-2" /></label>
            <label class="block space-y-1 text-sm"><span>Mã kết nối</span><input v-model="drafts[resource.key].token" type="password" autocomplete="new-password" :placeholder="state.connections[resource.key].token_configured ? 'Đã lưu; để trống để giữ nguyên' : 'Nhập mã được quản trị viên cấp'" class="w-full rounded-lg border p-2" /></label>
            <label v-if="state.connections[resource.key].token_configured" class="flex gap-2 text-sm"><input v-model="drafts[resource.key].clear_token" type="checkbox" />Xóa mã kết nối đã lưu</label>
          </template>
          <label v-if="resource.key === 'database'" class="block space-y-1 text-sm"><span>Tên database cần đọc</span><input v-model.trim="drafts.database.database" placeholder="Mặc định theo kết nối" class="w-full rounded-lg border p-2" /></label>
          <button v-if="state.editable" type="button" class="rounded-lg border px-3 py-2 text-sm disabled:opacity-50" :disabled="!dirty[resource.key]" @click="save(resource.key)">Lưu kết nối</button>
        </fieldset>
        <p v-if="drafts[resource.key].location === 'same_machine' && !state.same_machine_available" class="text-sm text-amber-800">Chưa cấu hình bộ kết nối trên máy chạy Tool. Quản trị viên cần kết nối bộ thu thập của máy này một lần.</p>
        <p v-if="dirty[resource.key]" class="text-sm text-amber-800">Có thay đổi chưa lưu. Lưu kết nối trước khi thu thập.</p>
        <button type="button" class="rounded-lg bg-[#3E6AE1] px-3 py-2 text-sm text-white disabled:opacity-50" :disabled="busy[resource.key] || loading || dirty[resource.key] || (drafts[resource.key].location === 'same_machine' && !state.same_machine_available)" @click="collect(resource.key)">{{ busy[resource.key] ? 'Đang thực hiện…' : 'Thu thập thông tin' }}</button>
        <p v-if="errors[resource.key]" role="alert" class="break-words rounded-lg bg-red-50 p-3 text-sm text-red-800">{{ errors[resource.key] }}</p>
        <p v-if="notices[resource.key]" role="status" class="text-sm text-emerald-800">{{ notices[resource.key] }}</p>
        <div v-if="reports[resource.key]" class="space-y-2 border-t pt-3 text-sm">
          <p class="font-medium">{{ reports[resource.key]!.host }} · {{ locationName(reports[resource.key]!.location) }}</p>
          <p class="text-xs text-neutral-500">{{ new Date(reports[resource.key]!.checked_at).toLocaleString() }}</p>
          <p v-if="reports[resource.key]!.details.path" class="break-all">{{ reports[resource.key]!.details.path }}</p>
          <template v-if="resource.key === 'server'">
            <p v-for="connector in reports.server!.details.connectors" :key="connector.port">{{ connector.secure ? 'TLS' : connector.protocol }} :{{ connector.port }} — {{ connector.listening ? 'Đang lắng nghe' : 'Chưa lắng nghe' }}</p>
            <p class="text-neutral-500">Trạng thái cổng chưa xác nhận ứng dụng khởi động thành công.</p>
            <details><summary>Ứng dụng trên Tomcat</summary><ul class="max-h-40 overflow-auto"><li v-for="app in reports.server!.details.applications" :key="app" class="break-all">{{ app }}</li></ul></details>
          </template>
          <template v-if="resource.key === 'database'">
            <p>PostgreSQL {{ reports.database!.details.version }} · {{ reports.database!.details.database }}</p>
            <details><summary>Danh sách database</summary><p v-for="name in reports.database!.details.databases" :key="name">{{ name }}</p></details>
            <details><summary>Thống kê bảng (tối đa 500)</summary><p class="my-2 text-xs text-neutral-500">Số record là ước tính thống kê.</p><div class="max-h-64 overflow-auto"><table class="w-full text-left text-xs"><thead><tr><th>Bảng</th><th>Ước tính record</th></tr></thead><tbody><tr v-for="table in reports.database!.details.tables" :key="`${table.schema}.${table.table}`"><td class="break-all py-1">{{ table.schema }}.{{ table.table }}</td><td>{{ table.estimated_rows.toLocaleString() }}</td></tr></tbody></table></div></details>
          </template>
          <template v-if="resource.key === 'repository'">
            <p>Loại: {{ reports.repository!.details.kind }}</p><ul class="max-h-48 overflow-auto"><li v-for="entry in reports.repository!.details.entries" :key="entry.name" class="break-all">{{ entry.name }} · {{ entry.kind }}</li></ul>
          </template>
          <details class="text-xs text-neutral-500"><summary>Thông tin máy</summary><p>Hệ điều hành được nhận diện: {{ reports[resource.key]!.platform }}</p></details>
        </div>
      </article>
    </div>
    <p class="text-sm text-neutral-500">Thu thập thông tin chỉ đọc tài nguyên. Các tác vụ đổi phiên bản bên dưới dùng cấu hình triển khai đã được quản trị viên cấp.</p>
  </section>
</template>

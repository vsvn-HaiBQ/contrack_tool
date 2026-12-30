<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { onBeforeRouteLeave, useRouter } from "vue-router";
import { dailyApi, emptyEditorial, type Editorial, type FollowUp, type Presentation, type Report, type SourceConfig, type Suggestion, type Ticket } from "./api";
import TicketProgress from "./TicketProgress.vue";
import TaskProgress from "./TaskProgress.vue";
import TaskChanges from "./TaskChanges.vue";
import ReportTabs from "./ReportTabs.vue";
import MemberWorkView from "./MemberWorkView.vue";
import TicketReportTable from "./TicketReportTable.vue";
import { compareReportTickets } from "./grouping";
import ReportPresentation from "./ReportPresentation.vue";
import TicketLinks from "./TicketLinks.vue";
import "./report-colors.css";
import { translate, readReportLanguage, saveReportLanguage } from "./i18n";
import { boxApi } from "../box/api";
import { startBoxAuthorization } from "../box/connection";
import { sessionState } from "../../shared/session";
import { startLocalReview, syncLocalReviews } from "./codexReview";

const router = useRouter();
const today = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const day = ref(today());
const loadedDay = ref(day.value);
const report = ref<Report | null>(null);
const config = ref<SourceConfig | null>(null);
const configJson = ref("");
const configOpen = ref(false);
const codexOpen = ref(false);
const followupsOpen = ref(false);
const history = ref<{ date: string; published: boolean; is_weekly?: boolean }[]>([]);
const busy = ref(false);
const error = ref("");
const notice = ref("");
const dirty = ref(false);
const presentation = ref<Presentation | null>(null);
const language = ref(readReportLanguage());
watch(language, saveReportLanguage);
const tMessage = (message: string) => translate(language.value, message);
const stateLabel = (value: string) => tMessage(({ open: "Còn mở", resolved: "Đã có kết quả", cancelled: "Không tiếp tục", queued: "Chờ xử lý", running: "Đang chạy", succeeded: "Hoàn tất", failed: "Thất bại" } as Record<string, string>)[value] || value);
const jobTone = (value: string) => ({ queued: "new", running: "active", succeeded: "done", failed: "danger" } as Record<string, string>)[value] || "new";
const followEdit = ref<FollowUp | null>(null);
const search = ref("");
const reportTab = ref<"tickets" | "members">("tickets");
let poll: number | undefined;
const stages = ["Dev", "Checklist", "Run test", "Fixbug", "Study & Est", "Test"];
const fieldLabels: Record<string, string> = { jp: "VSJP", vn: "VSVN", title: "Tiêu đề", group: "Nhóm / version", assignee: "Phụ trách", status: "Trạng thái", stage: "Công đoạn (dạng nhiều dòng)", task_id: "Mã công đoạn ổn định", percent: "% tổng / công đoạn", est: "Est", spent: "Spent", remain: "Remain", expected_date: "Ngày dự kiến", actual_date: "Ngày thực tế", push_date: "Ngày push", updated_at: "Dấu cập nhật đáng tin cậy", notes: "Ghi chú" };
const tickets = computed(() => (report.value?.draft.tickets ?? []).filter(t => `${t.aliases.join(" ")} ${t.title} ${t.assignee || ""}`.toLowerCase().includes(search.value.toLowerCase())).sort((a, b) => compareReportTickets(a, b, report.value!.draft.editorials)));
const pinned = computed(() => report.value?.draft.tickets.filter(t => edit(t).pinned).length ?? 0);
const openFollowups = computed(() => report.value?.followups.filter(f => f.status === "open").length ?? 0);
const unapproved = computed(() => report.value?.draft.tickets.filter(t => !edit(t).approved).length ?? 0);
const analysisActive = computed(() => report.value?.jobs.some(j => ["queued", "running"].includes(j.status)) ?? false);
const text = (vi: string, jp: string) => language.value === "vi" ? vi : jp;
const stamp = (value?: string | null) => value ? new Date(value).toLocaleString(language.value === "vi" ? "vi-VN" : "ja-JP") : "—";
const json = (value: unknown) => JSON.stringify(value, null, 2);

function edit(t: Ticket): Editorial { return report.value!.draft.editorials[t.key]; }
function apply(data: Report) {
  for (const t of data.draft.tickets) data.draft.editorials[t.key] ??= emptyEditorial();
  report.value = data;
  dirty.value = false;
}
function changed(t?: Ticket) { dirty.value = true; if (t) edit(t).approved = false; }
function togglePriority(t: Ticket) { edit(t).pinned = !edit(t).pinned; changed(); }
async function run(action: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true; error.value = ""; notice.value = "";
  try { await action(); } catch (e) { error.value = e instanceof Error ? e.message : String(e); }
  finally { busy.value = false; }
}
async function save() {
  if (!dirty.value || !report.value) return;
  apply(await dailyApi.save(loadedDay.value, { revision: report.value.revision, editorials: report.value.draft.editorials, acknowledgements: report.value.draft.acknowledgements }));
}
async function approveAll() {
  await run(async () => {
    if (!report.value || !unapproved.value) return;
    for (const ticket of report.value.draft.tickets) edit(ticket).approved = true;
    changed();
    await save();
    notice.value = "Đã duyệt và lưu toàn bộ ticket của ngày báo cáo.";
  });
}
async function setWeekly(event: Event) {
  const input = event.target as HTMLInputElement;
  const weekly = input.checked;
  await run(async () => {
    await save();
    apply(await dailyApi.save(loadedDay.value, { revision: report.value!.revision, is_weekly: weekly,
      editorials: report.value!.draft.editorials, acknowledgements: report.value!.draft.acknowledgements }));
    history.value = await dailyApi.history();
    notice.value = report.value!.published_at
      ? "Đã cập nhật dấu báo cáo tuần. Bản đã chốt giữ nguyên dữ liệu và mốc so sánh."
      : "Đã cập nhật mốc so sánh. Duyệt lại nội dung trước khi chốt.";
  });
  input.checked = !!report.value?.draft.is_weekly;
}
async function loadDay() {
  await run(async () => {
    try { await save(); } catch (e) { day.value = loadedDay.value; throw e; }
    apply(await dailyApi.report(day.value)); loadedDay.value = day.value;
    history.value = await dailyApi.history(); followEdit.value = null;
  });
}
async function fetchBox() { await run(async () => { await save(); apply(await dailyApi.fetch(day.value, report.value!.revision)); }); }
async function upload(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0]; if (!file) return;
  await run(async () => { await save(); const form = new FormData(); form.set("file", file); form.set("revision", String(report.value!.revision)); apply(await dailyApi.upload(day.value, form)); });
  input.value = "";
}
async function publish() {
  await run(async () => { await save(); await dailyApi.publish(day.value, report.value!.revision); apply(await dailyApi.report(day.value)); notice.value = "Đã chốt báo cáo. Có thể mở Trình bày."; });
}
async function present() { await run(async () => { await save(); const data = await dailyApi.presentation(day.value); presentation.value = data; }); }
async function analyze() {
  codexOpen.value = true;
  await run(async () => {
    await save();
    try {
      if (report.value!.codex_configured) await dailyApi.analyze(day.value, report.value!.revision);
      else {
        const codex = await startLocalReview(day.value, report.value!.revision, sessionState.userSettings.document_translation ?? {});
        notice.value = `${tMessage('Đang rà soát với Codex:')} ${codex.model} · ${codex.reasoning_effort || 'default'}`;
      }
    } finally { apply(await dailyApi.report(day.value)); }
  });
}
function accept(s: Suggestion) {
  const t = report.value?.draft.tickets.find(t => t.key === s.ticket_key); if (!t) return;
  const e = edit(t); e.summary_vi = s.summary_vi; e.summary_jp = s.summary_jp; e.next_vi = s.next_step;
  e.pinned = s.recommend_pin || e.pinned; changed(t); notice.value = "Đã đưa đề xuất vào phần biên tập. PM kiểm tra và đánh dấu duyệt trước khi chốt.";
}
async function saveConfig() {
  await run(async () => {
    let value: SourceConfig;
    try { value = JSON.parse(configJson.value) as SourceConfig; }
    catch { throw new Error("Cấu hình JSON không hợp lệ"); }
    for (const sheet of value.sheets) {
      sheet.columns = Object.fromEntries(Object.entries(sheet.columns).filter(([, col]) => col.trim()));
      for (const [stage, metrics] of Object.entries(sheet.stages)) sheet.stages[stage] = Object.fromEntries(Object.entries(metrics).filter(([, col]) => col.trim()));
    }
    config.value = await dailyApi.saveConfig(value); configJson.value = json(config.value); notice.value = "Đã lưu cấu hình nguồn.";
  });
}
function syncConfig() { configJson.value = json(config.value); }
function addSheet() { config.value?.sheets.push({ sheet: "", header_row: 1, columns: { jp: "A", vn: "B", title: "C" }, stages: Object.fromEntries(stages.map(s => [s, {}])) }); syncConfig(); }
function beginFollowup(t: Ticket) { followupsOpen.value = true; followEdit.value = { ticket_key: t.key, question: "", responsible: "VSJP", due_date: null, status: "open", outcome: "" }; }
async function saveFollowup() { await run(async () => { await save(); const value = { ...followEdit.value! }; if (!value.due_date) value.due_date = null; await dailyApi.followup(day.value, value); apply(await dailyApi.report(day.value)); followEdit.value = null; }); }
function aliasesFor(key: string) { return report.value?.draft.tickets.find(t => t.key === key)?.aliases || report.value?.followups.find(f => f.ticket_key === key)?.ticket_codes || []; }
function codes(key: string) { return aliasesFor(key).join(" / ") || `Ticket ${key.slice(0, 8)}`; }
async function connectBox() {
  const popup = window.open("about:blank", "contrack-daily-box", "width=650,height=750");
  await run(async () => {
    try {
      const status = await boxApi.authenticate();
      if (status.configured && status.connected) {
        popup?.close();
        notice.value = "Đang dùng kết nối Box hiện có của tài khoản. Có thể lấy tiến độ từ Box.";
        return;
      }
      if (!status.configured || !status.authorization_required) throw new Error(status.message);
      if (!popup) throw new Error("Trình duyệt đã chặn cửa sổ Box. Cho phép popup và thử lại.");
      const result = await startBoxAuthorization();
      popup.location.href = result.authorize_url;
      notice.value = "Hoàn tất xác thực Box trong cửa sổ vừa mở, rồi bấm Lấy tiến độ từ Box.";
    } catch (e) { popup?.close(); throw e; }
  });
}
function beforeLeave(e: BeforeUnloadEvent) { if (dirty.value) { e.preventDefault(); e.returnValue = ""; } }
onBeforeRouteLeave(async () => {
  if (busy.value) return false;
  try { await save(); return true; }
  catch (e) { error.value = e instanceof Error ? e.message : String(e); return false; }
});
let syncingAnalysis = false;
onMounted(async () => {
  window.addEventListener("beforeunload", beforeLeave);
  await run(async () => { const [c, r, h] = await Promise.all([dailyApi.config(), dailyApi.report(day.value), dailyApi.history()]); config.value = c; configJson.value = json(c); apply(r); history.value = h; });
  poll = window.setInterval(async () => {
    if (!analysisActive.value || busy.value || presentation.value || syncingAnalysis) return;
    const pollingDay = loadedDay.value;
    syncingAnalysis = true;
    try {
      await syncLocalReviews(pollingDay, report.value!.jobs);
      const data = await dailyApi.report(pollingDay);
      if (report.value && loadedDay.value === pollingDay) report.value.jobs = data.jobs.map(j => ({ ...j, stale: j.stale || dirty.value || data.revision !== report.value!.revision }));
    } catch { /* Keep current draft during transient network failures. */ }
    finally { syncingAnalysis = false; }
  }, 4000);
});
onBeforeUnmount(() => { window.clearInterval(poll); window.removeEventListener("beforeunload", beforeLeave); });
</script>

<template>
  <main v-if="presentation" class="daily presentation" :lang="language === 'vi' ? 'vi' : 'ja'" data-testid="daily-presentation">
    <header class="present-head"><div><p class="eyebrow">{{ tMessage("CONTRACK · DAILY REPORT") }}</p><h1>{{ presentation.report_date }}<span v-if="presentation.is_weekly" class="report-period">{{ tMessage("Báo cáo tuần") }}</span></h1><p>{{ text('So với bản đã chốt ngày', '比較対象の確定日') }} {{ presentation.baseline_date || text('Chưa có', 'なし') }}</p></div><div class="toolbar"><button data-testid="daily-language-toggle" @click="language = language === 'vi' ? 'jp' : 'vi'">{{ language === 'vi' ? '日本語' : 'Tiếng Việt' }}</button><button @click="presentation = null">{{ text('Về chuẩn bị', '準備に戻る') }}</button></div></header>
    <ReportPresentation :report="presentation" :language="language" />
  </main>

  <main v-else class="daily" :lang="language === 'vi' ? 'vi' : 'ja'" data-testid="daily-prepare">
    <header class="page-head"><div><p class="eyebrow">{{ tMessage("CONTRACK · DAILY REPORT") }}</p><h1>{{ tMessage("Daily Report") }}</h1><p class="muted">{{ tMessage("Chuẩn bị tiến độ, chốt nội dung và trình bày cùng khách hàng.") }}</p></div><div class="toolbar"><button data-testid="daily-language-toggle" @click="language = language === 'vi' ? 'jp' : 'vi'">{{ language === 'vi' ? '日本語' : 'Tiếng Việt' }}</button><button :disabled="busy" @click="configOpen = !configOpen">{{ tMessage("Cấu hình nguồn") }}</button><button :disabled="busy || !report?.published_at" class="primary" @click="present">{{ tMessage("Trình bày ↗") }}</button></div></header>
    <div class="toolbar" style="margin-bottom:18px"><button :disabled="busy" @click="router.push({ name: 'daily-report-published' })">{{ tMessage('Xem báo cáo đã chốt') }}</button></div>
    <p v-if="error" class="alert danger" role="alert">{{ tMessage(error) }} <button v-if="!dirty" :disabled="busy" @click="loadDay">{{ tMessage("Tải lại") }}</button></p>
    <p v-if="notice" class="alert success" role="status">{{ tMessage(notice) }}</p>
    <p class="alert">{{ tMessage('Đọc ticket từ Estimate và Defect/Defects; ghép tiến độ Est_Test vào ticket tương ứng. Các sheet bổ sung được đọc khi có trong file và được bật trong cấu hình nguồn.') }} {{ tMessage('Dùng nút Nhập workbook để thử bằng Excel; không cần kết nối Box.') }}</p>

    <section v-if="configOpen && config" class="panel config">
      <h2>{{ tMessage("Nguồn tiến độ") }}</h2><p class="muted">{{ tMessage("Điền chữ cột Excel (A, B, AA...). Bỏ trống trường không có trong nguồn. Cấu hình áp dụng từ lần lấy dữ liệu tiếp theo.") }}</p>
      <label class="source-layout">{{ tMessage('Cấu trúc dữ liệu') }}<select v-model="config.layout" @change="syncConfig"><option value="auto">{{ tMessage('Tự nhận diện mẫu Estimate') }}</option><option value="estimate">{{ tMessage('Mẫu Estimate (ticket và công việc con)') }}</option><option value="mapped">{{ tMessage('Ánh xạ cột thủ công') }}</option></select></label>
      <p v-if="config.layout !== 'mapped'" class="muted">{{ tMessage('Mẫu Estimate: A = VSVN, B = VSJP, C = tiêu đề; D/E = công việc con; J/K = % Dev/Test; U/V = ngày push thực tế/dự kiến; W/Y = ghi chú VI/JP. Dữ liệu bắt đầu từ dòng 4.') }}</p>
      <div class="toolbar source-supplements"><label class="check"><input v-model="config.include_defects" type="checkbox" @change="syncConfig" />{{ tMessage('Thêm ticket từ Defect / Defects') }}</label><label class="check"><input v-model="config.include_test" type="checkbox" @change="syncConfig" />{{ tMessage('Ghép tiến độ từ Est_Test') }}</label></div>
      <p class="muted">{{ tMessage('Defect/Defects dùng cùng mẫu Estimate. Est_Test: B = mã JP; G/H = % Checklist/Execute; J/K = Spent; O/P = người phụ trách. Không tạo ticket riêng từ Est_Test.') }}</p>
      <div class="toolbar source-actions"><label>{{ tMessage("Box file ID") }} <input v-model="config.box_file_id" inputmode="numeric" placeholder="123456789" @input="syncConfig" /></label><button :disabled="busy" @click="connectBox">{{ tMessage("Kết nối Box") }}</button><button :disabled="busy" @click="dailyApi.sample">{{ tMessage("Tải workbook mẫu") }}</button></div>
      <div class="toolbar"><label>{{ tMessage("Ô số không có định dạng %") }} <select v-model="config.percent_scale" @change="syncConfig"><option value="points">{{ tMessage("68 nghĩa là 68%") }}</option><option value="fraction">{{ tMessage("0.68 nghĩa là 68%") }}</option></select></label><label class="check"><input v-model="config.remain_is_effort" type="checkbox" @change="syncConfig" /> {{ tMessage("Remain là công sức còn lại để hoàn tất") }}</label></div>
      <p class="muted">{{ tMessage("Công đoạn bắt buộc, khi thực sự có dữ liệu áp dụng:") }}</p><div class="toolbar"><label v-for="s in stages" :key="s" class="check"><input v-model="config.required_stages" :value="s" type="checkbox" @change="syncConfig" />{{ tMessage(s) }}</label></div>
      <div v-for="(sheet, index) in config.sheets" v-show="config.layout === 'mapped'" :key="index" class="sheet-map"><div class="toolbar"><label>{{ tMessage("Sheet") }} <input v-model="sheet.sheet" @input="syncConfig" /></label><label>{{ tMessage("Dòng tiêu đề") }} <input v-model.number="sheet.header_row" type="number" min="1" max="500" @input="syncConfig" /></label><button v-if="config.sheets.length > 1" @click="config.sheets.splice(index, 1); syncConfig()">{{ tMessage("Bỏ sheet") }}</button></div>
        <div class="mapping-grid"><label v-for="(label, field) in fieldLabels" :key="field">{{ tMessage(label) }}<input v-model="sheet.columns[field]" maxlength="3" placeholder="—" @input="syncConfig" /></label></div>
        <details><summary>{{ tMessage("Ánh xạ công đoạn dạng cột ngang") }}</summary><div v-for="stage in stages" :key="stage" class="toolbar stage-map"><strong>{{ tMessage(stage) }}</strong><template v-if="sheet.stages[stage]"><label v-for="metric in ['percent', 'est', 'spent', 'remain', 'expected_date', 'actual_date', 'push_date', 'updated_at']" :key="metric">{{ tMessage(fieldLabels[metric] || metric) }}<input v-model="sheet.stages[stage][metric]" maxlength="3" placeholder="—" @input="syncConfig" /></label></template><button v-else @click="sheet.stages[stage] = {}; syncConfig()">{{ tMessage("Thêm ánh xạ") }}</button></div></details>
      </div>
      <div class="toolbar"><button v-if="config.layout === 'mapped'" @click="addSheet">{{ tMessage("+ Sheet") }}</button><button :disabled="busy" class="primary" @click="saveConfig">{{ tMessage("Lưu cấu hình") }}</button></div>
      <details><summary>{{ tMessage("Cấu hình JSON / tên công đoạn nguồn") }}</summary><p class="muted">{{ tMessage("stage_names ánh xạ tên nguồn sang Dev, Checklist, Run test, Fixbug. JSON được dùng khi bấm Lưu cấu hình.") }}</p><textarea v-model="configJson" class="json-editor" rows="12" spellcheck="false" /></details>
    </section>

    <section class="panel controls"><div class="toolbar"><label class="report-date"><span>{{ tMessage("Ngày báo cáo") }}</span><input v-model="day" :aria-label='tMessage("Ngày báo cáo")' type="date" :disabled="busy" @change="loadDay" /></label><label class="check weekly-check"><input type="checkbox" :checked="!!report?.draft.is_weekly" :disabled="busy || !report" @change="setWeekly" />{{ tMessage("Báo cáo tuần") }}</label><select v-if="history.length" :aria-label='tMessage("Lịch sử báo cáo")' :value="day" :disabled="busy" @change="day = ($event.target as HTMLSelectElement).value; loadDay()"><option :value="today()">{{ tMessage("Hôm nay") }}</option><option v-for="h in history" :key="h.date" :value="h.date">{{ h.date }} · {{ tMessage(h.published ? 'Đã chốt' : 'Nháp') }}{{ h.is_weekly ? ' · ' + tMessage('Báo cáo tuần') : '' }}</option></select><span class="spacer" /><button :disabled="busy || !report" @click="fetchBox">{{ tMessage("Lấy tiến độ từ Box") }}</button><label class="upload-button" :class="{ disabled: busy }">{{ tMessage("Nhập workbook") }}<input type="file" accept=".xlsx,.xlsm" :disabled="busy || !report" @change="upload" /></label><button :disabled="busy || !dirty" @click="run(async () => { await save(); notice = 'Đã lưu bản nháp.'; })">{{ tMessage("Lưu nháp") }}{{ dirty ? ' •' : '' }}</button><button class="primary" :disabled="busy || !report?.draft.tickets.length || !!report?.published_at" @click="publish">{{ tMessage("Chốt báo cáo") }}</button></div>
      <div v-if="report" class="source-line"><span>{{ tMessage("Bản nháp r") }}{{ report.revision }}</span><span>{{ tMessage(report.draft.is_weekly ? "Mốc tuần:" : "Mốc:") }} {{ report.draft.baseline_date || tMessage(report.draft.is_weekly ? 'Chưa có báo cáo tuần đã chốt trước ngày này' : 'Chưa có bản đã chốt trước ngày này') }}</span><span>{{ tMessage("Nguồn:") }} {{ report.draft.source?.name || tMessage('Chưa lấy dữ liệu') }}</span><span>{{ tMessage("Lấy lúc:") }} {{ stamp(report.draft.source?.fetched_at) }}</span><span v-if="report.draft.source?.version">{{ tMessage("Box version:") }} {{ report.draft.source.version }}</span><span v-if="report.draft.source?.sheets?.length">{{ tMessage("Các sheet đã đọc:") }} {{ report.draft.source.sheets.join(" / ") }}</span></div>
      <p v-if="report?.draft.is_weekly" class="muted">{{ tMessage("Ngày báo cáo tuần so sánh với báo cáo tuần đã chốt gần nhất trước đó.") }}</p>
      <p v-if="report?.published_at" class="alert success">{{ tMessage("Đã chốt lúc") }} {{ stamp(report.published_at) }}{{ tMessage(". Bản Trình bày giữ nguyên dữ liệu đã chốt. Nội dung mới tiếp tục được lưu trong nháp.") }}</p>
      <p v-if="report?.last_error" class="alert danger" role="alert">{{ tMessage(report.last_error) }}{{ tMessage(". Đang giữ bản đã lưu lúc") }} {{ stamp(report.draft.source?.fetched_at) }}.</p>
      <p v-if="busy" class="muted" role="status">{{ tMessage("Đang xử lý…") }}</p>
    </section>

    <template v-if="report">
      <div class="stats"><div class="dr-tone" data-report-tone="active"><span>{{ tMessage("Ticket trong nguồn") }}</span><strong>{{ report.draft.tickets.length }}</strong></div><div class="dr-tone" data-report-tone="confirm"><span>{{ tMessage("Ưu tiên confirm") }}</span><strong>{{ pinned }}</strong></div><div class="dr-tone" data-report-tone="pending"><span>{{ tMessage("Việc còn mở") }}</span><strong>{{ openFollowups }}</strong></div></div>

      <div class="support-panels">
      <section class="panel support-panel">
        <div class="section-head support-head">
          <div class="support-heading"><h2><button type="button" class="support-toggle" :aria-expanded="codexOpen" aria-controls="daily-codex-panel" @click="codexOpen = !codexOpen"><span aria-hidden="true">{{ codexOpen ? '▾' : '▸' }}</span>{{ tMessage("Rà soát cùng Codex") }}</button></h2><span v-if="report.jobs[0]" class="badge dr-tone" :data-report-tone="jobTone(report.jobs[0].status)">{{ stateLabel(report.jobs[0].status) }}</span></div>
          <button :disabled="busy || analysisActive || !report.draft.tickets.length" @click="analyze">{{ tMessage(analysisActive ? 'Đang phân tích…' : 'Phân tích bản nháp') }}</button>
        </div>
        <div v-show="codexOpen" id="daily-codex-panel" class="support-body"><p v-if="!report.codex_configured" class="muted">{{ tMessage('Dùng kết nối Codex CLI hiện có trên Local Server. Model và Reasoning được kiểm tra trước khi chạy.') }}</p><p class="muted">{{ tMessage('Đề xuất gắn với phiên bản nháp. PM chọn đưa vào biên tập rồi duyệt.') }}</p>
        <details v-for="job in report.jobs" :key="job.id" class="analysis-job" :open="job === report.jobs[0]"><summary>{{ tMessage("Nháp r") }}{{ job.revision }} · <span class="badge dr-tone" :data-report-tone="jobTone(job.status)">{{ stateLabel(job.status) }}</span> <span v-if="job.stale" class="badge">{{ tMessage("Dữ liệu đã thay đổi") }}</span></summary><p v-if="job.error" class="alert danger">{{ tMessage(job.error || '') }}</p><article v-for="s in job.result?.suggestions" :key="s.ticket_key" class="suggestion"><strong><TicketLinks :aliases="s.ticket_codes" :language="language" /> · {{ s.reason }}</strong><p>{{ s.summary_vi }}</p><p v-if="s.summary_jp">{{ s.summary_jp }}</p><p>{{ tMessage("Bước tiếp theo:") }} {{ s.next_step }}</p><p>{{ tMessage("Cần xác minh:") }} {{ s.verify.join(' · ') || '—' }}</p><details><summary>{{ tMessage("Căn cứ dữ liệu") }}</summary><p v-for="e in s.evidence" :key="e">{{ e }}</p></details><button :disabled="job.stale || busy || !report.draft.tickets.some(t => t.key === s.ticket_key)" @click="accept(s)">{{ tMessage("Đưa vào biên tập") }}</button></article></details>
        </div>
      </section>

      <section class="panel support-panel">
        <div class="section-head support-head"><h2><button type="button" class="support-toggle" :aria-expanded="followupsOpen" aria-controls="daily-followups-panel" @click="followupsOpen = !followupsOpen"><span aria-hidden="true">{{ followupsOpen ? '▾' : '▸' }}</span>{{ tMessage("Việc cần theo dõi") }}<span class="support-count dr-tone" data-report-tone="pending" :title="tMessage('Việc còn mở')">{{ openFollowups }}</span></button></h2></div>
        <div v-show="followupsOpen" id="daily-followups-panel" class="support-body"><p class="muted">{{ tMessage("Giữ qua các kỳ đến khi PM ghi nhận kết quả") }}</p><div v-if="!report.followups.length" class="muted">{{ tMessage("Mở ticket bên dưới để thêm câu hỏi hoặc quyết định cần chốt.") }}</div><div v-for="f in report.followups" :key="f.id" class="followup"><div><TicketLinks v-if="aliasesFor(f.ticket_key).length" :aliases="aliasesFor(f.ticket_key)" :language="language" /><strong v-else>{{ codes(f.ticket_key) }}</strong><span class="badge dr-tone" :data-report-tone="f.status === 'resolved' ? 'done' : f.status === 'open' ? 'pending' : 'new'">{{ stateLabel(f.status) }}</span><p>{{ f.question }}</p><p class="muted">{{ f.responsible }} · {{ f.due_date || tMessage('Chưa có mốc') }}<span v-if="f.outcome"> · {{ f.outcome }}</span></p></div><button :disabled="busy" @click="followEdit = { ...f }">{{ tMessage("Cập nhật kết quả") }}</button></div>
        <form v-if="followEdit" class="follow-form" @submit.prevent="saveFollowup"><h3><TicketLinks v-if="aliasesFor(followEdit.ticket_key).length" :aliases="aliasesFor(followEdit.ticket_key)" :language="language" /><template v-else>{{ codes(followEdit.ticket_key) }}</template></h3><label>{{ tMessage("Câu hỏi / quyết định cần chốt") }}<textarea v-model="followEdit.question" required /></label><div class="toolbar"><label>{{ tMessage("Bên phụ trách") }}<input v-model="followEdit.responsible" required /></label><label>{{ tMessage("Mốc") }}<input v-model="followEdit.due_date" type="date" /></label><label>{{ tMessage("Trạng thái") }}<select v-model="followEdit.status"><option value="open">{{ tMessage("Còn mở") }}</option><option value="resolved">{{ tMessage("Đã có kết quả") }}</option><option value="cancelled">{{ tMessage("Không tiếp tục") }}</option></select></label></div><label>{{ tMessage("Kết quả PM ghi nhận") }}<textarea v-model="followEdit.outcome" :required="followEdit.status !== 'open'" /></label><div class="toolbar"><button type="submit" class="primary" :disabled="busy">{{ tMessage("Lưu việc theo dõi") }}</button><button type="button" @click="followEdit = null">{{ tMessage("Đóng") }}</button></div></form>
        </div>
      </section>
      </div>

      <section><div class="section-head ticket-list-head"><div><h2>{{ tMessage("Tiến độ & nội dung báo cáo") }}</h2><p class="muted">{{ tMessage("% giữ nguyên chỉ có nghĩa là chưa thấy thay đổi; PM đối chiếu dấu cập nhật nếu nguồn có.") }}</p></div><div class="toolbar ticket-list-actions"><input v-show="reportTab === 'tickets'" v-model="search" type="search" :aria-label='tMessage("Tìm ticket")' :placeholder='tMessage("Tìm mã, tiêu đề, người phụ trách…")' /><button class="primary" :disabled="busy || !unapproved" @click="approveAll">{{ tMessage("Duyệt toàn bộ") }}</button></div></div>
        <ReportTabs v-model="reportTab" :language="language" id-prefix="draft-report" />
        <div v-show="reportTab === 'tickets'" id="draft-report-panel-tickets" role="tabpanel" aria-labelledby="draft-report-tab-tickets">
        <div v-if="!report.draft.tickets.length" class="panel empty"><h2>{{ tMessage("Bắt đầu báo cáo ngày") }} {{ day }}</h2><p>{{ tMessage("Nhập file Excel có sheet Estimate để kiểm thử. Ánh xạ cột trong Cấu hình nguồn cần khớp với file bạn cung cấp.") }}</p><button @click="configOpen = true">{{ tMessage("Mở cấu hình nguồn") }}</button></div>
        <TicketReportTable v-if="report.draft.tickets.length" :key="loadedDay" :tickets="tickets" :editorials="report.draft.editorials" :language="language" :baseline-date="report.draft.baseline_date" :report-date="report.draft.report_date" :searching="!!search.trim()" @toggle-priority="togglePriority">
          <template #detail="{ ticket: t }">
          <div class="ticket-body"><TicketProgress :ticket="t" :language="language" /><TaskChanges :changes="t.task_changes" :language="language" /><TaskProgress :tasks="t.tasks || []" :language="language" /><p v-for="(check, index) in t.update_checks" :key="index" class="alert">{{ tMessage(check.reason) }} · {{ check.stage }} {{ check.assignee }} · {{ check.updated_at }}</p><details v-if="t.changes?.length"><summary>{{ t.changes.length }} {{ tMessage("thay đổi trong nguồn") }}</summary><p v-for="(change, index) in t.changes" :key="index" class="change-line">{{ change.task }} {{ change.stage }} {{ tMessage(fieldLabels[change.field] || change.field) }}: {{ change.before ?? '—' }} → {{ change.after ?? '—' }}</p></details><p v-if="t.notes" class="source-note"><strong>{{ tMessage("Ghi chú nguồn:") }}</strong> {{ t.notes }}</p><p v-if="t.notes_jp" class="source-note" lang="ja"><strong>{{ tMessage('Ghi chú nguồn (JP):') }}</strong> {{ t.notes_jp }}</p>
            <div class="editor-toolbar toolbar"><label>{{ tMessage("Thứ tự nói") }}<input v-model.number="edit(t).position" type="number" min="0" max="100000" @input="changed()" /></label><label class="check approved"><input v-model="edit(t).approved" type="checkbox" @change="changed()" />{{ tMessage("PM duyệt nội dung cho khách") }}</label><button @click="beginFollowup(t)">{{ tMessage("+ Việc cần theo dõi") }}</button></div>
            <div class="editor-grid"><div v-for="lang in ['vi', 'jp'] as const" :key="lang"><h3>{{ lang === 'vi' ? 'Tiếng Việt' : '日本語' }}</h3><label v-for="(labels, field) in { summary: 'Tình hình', impact: 'Ảnh hưởng', next: 'Bước tiếp theo', question: 'Cần khách xác nhận' }" :key="field">{{ translate(lang, labels) }}<textarea v-model="edit(t)[`${field}_${lang}` as 'summary_vi']" rows="2" @input="changed(t)" /></label></div></div>
            <label class="internal-note">{{ tMessage("Ghi chú riêng của PM") }}<textarea v-model="edit(t).internal_note" rows="2" @input="changed()" /></label><details><summary>{{ tMessage("Đối chiếu dòng / ô gốc") }}</summary><pre>{{ json(t.rows) }}</pre></details>
          </div>
          </template>
        </TicketReportTable>
        </div>
        <div v-if="reportTab === 'members'" id="draft-report-panel-members" role="tabpanel" aria-labelledby="draft-report-tab-members"><MemberWorkView :items="report.draft.member_work || []" :language="language" :report-date="report.draft.report_date" :baseline-date="report.draft.baseline_date" /></div>
      </section>
    </template>
  </main>
</template>

<style scoped>
.daily{min-width:0;width:100%}
.daily{max-width:1520px;margin:0 auto;padding:28px 32px 64px;color:#243044;font-size:14px}.page-head,.present-head{display:flex;justify-content:space-between;gap:24px;align-items:center;margin-bottom:26px}.eyebrow{font-size:10px;letter-spacing:.17em;font-weight:700;color:#718097;margin:0 0 8px}h1{font-size:30px;letter-spacing:-.04em;line-height:1.2;margin:0 0 8px;font-weight:650}h2{font-size:16px;font-weight:650;margin:0}h3{font-size:12px;font-weight:650;margin:12px 0 6px}p{margin:6px 0;line-height:1.6}.muted{color:#728096;font-size:12px}.panel{border:1px solid #e1e6ee;border-radius:12px;padding:20px;margin-bottom:18px;background:#fff}.toolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap}.spacer{flex:1}button,.upload-button{border:1px solid #d8dfe9;border-radius:7px;background:white;padding:9px 13px;font-size:12px;font-weight:600;color:#3d4a60;white-space:nowrap}button:hover,.upload-button:hover{background:#f5f7fb}button.primary{background:#335fcb;color:white;border-color:#335fcb}button:disabled,.disabled{opacity:.45;cursor:default}label{display:flex;flex-direction:column;gap:5px;font-size:11px;font-weight:600;color:#66748b}input,select,textarea{border:1px solid #dbe2ec;background:white;border-radius:6px;padding:8px 10px;color:#243044;font-size:13px;min-width:0}input:focus,textarea:focus,select:focus{outline:2px solid #b9cef9;outline-offset:1px}textarea{resize:vertical;width:100%;font-weight:400;line-height:1.5}.check{display:flex;flex-direction:row;align-items:center;gap:7px;font-size:12px;font-weight:500}.check input{accent-color:#335fcb}.upload-button{display:block;cursor:pointer}.upload-button input{display:none}.source-line{display:flex;gap:8px 24px;flex-wrap:wrap;border-top:1px solid #eef1f5;margin-top:16px;padding-top:12px;font-size:11px;color:#78859a}.alert{padding:10px 13px;background:#fff8e9;border:1px solid #efdfb9;border-radius:7px;font-size:12px;margin:12px 0}.danger{background:#fff3f1;border-color:#edcfca;color:#9a3d30}.success{background:#f0f8f4;border-color:#cce7d9;color:#276b50}.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;margin:22px 0}.stats>div{padding:18px 20px;border:1px solid #e1e6ee;border-radius:10px;display:flex;align-items:center;justify-content:space-between}.stats span{font-size:12px;color:#6a778d}.stats strong{font-size:25px;font-weight:600}.section-head{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:12px}.ticket-list-head{margin-top:26px}.ticket-list-head input{width:290px}.count{display:inline-block;padding:2px 8px;background:#edf1f7;border-radius:6px;margin-left:8px;font-size:12px;color:#6a7890}.ticket{border:1px solid #dfe5ed;border-radius:10px;background:#fff;margin:10px 0;overflow:hidden}.ticket-heading{padding:16px 18px;display:flex;align-items:center;gap:12px;flex-wrap:wrap;cursor:pointer;list-style:disclosure-closed}.ticket-heading strong{font-size:13px;flex:1;min-width:180px}.codes{font-size:11px;color:#4268b5;font-weight:650}.badge{border-radius:5px;background:#eef2f8;color:#536581;padding:3px 8px;font-size:10px;font-weight:600}.pending{background:#fff2cf;color:#986817}.pin{color:#b68a30}.ticket-body{padding:0 18px 18px;border-top:1px solid #e9edf3}.ticket-body>.progress-scroll{margin:12px -6px}.editor-toolbar{border-top:1px solid #e9edf3;padding-top:16px;margin-top:16px}.editor-toolbar input[type=number]{width:75px}.approved{margin-left:auto;color:#2a7151}.editor-grid,.narrative{display:grid;grid-template-columns:1fr 1fr;gap:20px}.editor-grid label{margin-bottom:10px}.source-note,.narrative p{white-space:pre-wrap;font-size:13px}.internal-note{margin:12px 0;background:#f8f9fc;padding:12px;border-radius:7px}.followup{display:flex;align-items:center;justify-content:space-between;gap:20px;border-top:1px solid #e9edf3;padding:12px 0}.followup .badge{margin-left:8px}.follow-form{display:grid;gap:12px;margin-top:14px;background:#f7f9fc;border-radius:8px;padding:16px}.suggestion{border-left:3px solid #d6aa56;background:#fffcf5;margin:14px 0;padding:12px 16px}pre{overflow:auto;max-height:300px;background:#f5f7fa;padding:12px;border-radius:6px;font-size:11px;white-space:pre-wrap;word-break:break-word}.analysis-job{margin:12px 0}.suggestion{border-color:#6c8bcc;background:#f6f8fd}.suggestion button{margin-top:10px}summary{cursor:pointer}.empty{text-align:center;padding:50px 20px;color:#718097}.empty h2{color:#33445f}.empty button{margin-top:12px}.sheet-map{border-top:1px solid #e5eaf1;margin:18px 0;padding-top:16px}.mapping-grid{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin:16px 0}.mapping-grid input{width:100%}.stage-map{margin:12px 0;align-items:end}.stage-map strong{width:70px;align-self:center}.stage-map input{width:80px}.config details{margin-top:14px}.json-editor{font-family:monospace;font-size:12px}.config p{margin-bottom:12px}.presentation{position:fixed;inset:0;z-index:1000;overflow-y:auto;background:#f7f9fc;max-width:none;padding:36px max(32px,calc((100vw - 1400px)/2)) 80px}.present-head{border-bottom:1px solid #dce3ee;padding-bottom:25px}.present-head h1{font-size:34px}.group-title{font-size:15px;font-weight:650;margin:24px 0 12px}.narrative{padding:4px 12px 12px}.narrative h3{color:#6a7990}.presentation .ticket-heading{padding:20px}.presentation .ticket-heading strong{font-size:16px}.change-line{font-size:12px;white-space:pre-wrap}
.badge.dr-tone{color:var(--dr-ink);background:var(--dr-bg);border:1px solid var(--dr-border)}.stats>.dr-tone{background:var(--dr-bg);border-color:var(--dr-border)}.stats>.dr-tone span,.stats>.dr-tone strong{color:var(--dr-ink)}
.report-date{flex-direction:row;align-items:center;gap:10px;white-space:nowrap}.report-date input{width:152px;height:38px}.controls .toolbar>button,.controls .toolbar>select,.controls .upload-button{height:38px;display:inline-flex;align-items:center;justify-content:center}
.weekly-check{min-height:38px;white-space:nowrap;color:#6d28d9}.weekly-check input{accent-color:#6d28d9}.report-period{margin-left:10px;color:#6d28d9;font-size:12px;font-weight:600;letter-spacing:normal}
.ticket-list-head{flex-wrap:wrap}.ticket-list-actions{min-width:0}.ticket-list-actions input{max-width:100%;flex:1 1 200px}.ticket-list-actions button{height:38px}
.config .source-layout{max-width:640px}.config .toolbar{align-items:flex-end;margin-top:14px;gap:12px}.config .toolbar>label{min-width:0;max-width:100%}.config input:not([type=checkbox]),.config select,.config .toolbar>button{height:38px;box-sizing:border-box;max-width:100%}.config .toolbar>.check{min-height:38px;align-self:flex-end}.config .mapping-grid{align-items:end;grid-template-columns:repeat(6,minmax(0,1fr))}.config .mapping-grid label{min-width:0}.config .stage-map>label{width:112px;flex:0 0 112px}.config .stage-map input{width:100%}.config .stage-map strong{display:flex;align-items:center;align-self:flex-end;min-height:38px}
@media(max-width:850px){.daily{padding:20px 14px 48px}.page-head,.present-head{align-items:flex-start;flex-direction:column}.stats{grid-template-columns:1fr;gap:8px}.mapping-grid,.config .mapping-grid{grid-template-columns:repeat(3,minmax(0,1fr))}.editor-grid,.narrative{grid-template-columns:1fr}.approved{margin-left:0}.ticket-list-head{align-items:flex-start;flex-direction:column}.presentation{padding:24px 16px 60px}.followup{align-items:flex-start;flex-direction:column}.controls .spacer{display:none}.config .stage-map strong{width:100%;flex-basis:100%;min-height:0}.config .stage-map>label{flex:1 1 112px}}
@media(max-width:560px){.config .mapping-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}
.stats{gap:8px;margin:12px 0}.stats>div{padding:8px 12px;gap:10px;border-radius:8px}.stats strong{font-size:20px}.stats span{font-size:11px}
.support-panels{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;align-items:start;margin-bottom:12px}.support-panel{min-width:0;padding:0;margin:0;border-radius:8px}.support-head{min-height:48px;margin:0;padding:8px 12px;gap:8px;flex-wrap:wrap}.support-heading{display:flex;align-items:center;gap:8px;min-width:0}.support-head h2{font-size:13px;min-width:0}.support-head>button{padding:6px 9px;font-size:11px}.support-toggle{display:flex;align-items:center;gap:7px;max-width:100%;padding:0;border:0;background:transparent;text-align:left;font-size:13px;font-weight:650;white-space:normal;cursor:pointer}.support-toggle:hover{background:transparent;color:#335fcb}.support-toggle:focus-visible{outline:2px solid #9fbae9;outline-offset:4px}.support-count{border:1px solid var(--dr-border);border-radius:5px;padding:1px 6px;color:var(--dr-ink);background:var(--dr-bg);font-size:11px}.support-body{padding:0 12px 12px;border-top:1px solid #eef1f5}.support-body>p{font-size:11px;margin-top:9px}.support-body .followup{gap:10px}.support-body .followup p{font-size:12px}.support-body .followup>button{padding:6px 8px;font-size:11px}.ticket-list-head{margin-top:12px;margin-bottom:8px}.ticket-list-head>.muted,.ticket-list-head p.muted{font-size:11px;margin:4px 0 0}
@media(max-width:850px){.stats{grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}.stats>div{padding:8px;gap:5px}.stats span{font-size:10px}.stats strong{font-size:18px}.support-panels{grid-template-columns:minmax(0,1fr);gap:8px}}

</style>

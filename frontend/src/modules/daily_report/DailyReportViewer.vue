<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { dailyApi, type Presentation, type SharedReport } from "./api";
import { readReportLanguage, saveReportLanguage, translate } from "./i18n";
import { sessionState } from "../../shared/session";
import { canEditDailyReport } from "../layout/navigation";
import ReportPresentation from "./ReportPresentation.vue";

const router = useRouter();
const language = ref(readReportLanguage());
watch(language, saveReportLanguage);
const tr = (message: string) => translate(language.value, message);
const history = ref<SharedReport[]>([]);
const selectedId = ref<number | null>(null);
const selected = computed(() => history.value.find(report => report.id === selectedId.value));
const presentation = ref<Presentation | null>(null);
const loading = ref(false);
const error = ref("");
const canEdit = computed(() => canEditDailyReport(sessionState.me));
const stamp = (value: string) => new Date(value).toLocaleString(language.value === "vi" ? "vi-VN" : "ja-JP");

async function loadPresentation() {
  presentation.value = null;
  if (selectedId.value == null) return;
  presentation.value = await dailyApi.sharedPresentation(selectedId.value);
}
async function load(refreshHistory = false) {
  if (loading.value) return;
  loading.value = true;
  error.value = "";
  try {
    if (refreshHistory) {
      history.value = await dailyApi.sharedHistory();
      if (!history.value.some(report => report.id === selectedId.value)) selectedId.value = history.value[0]?.id ?? null;
    }
    await loadPresentation();
  } catch (e) {
    presentation.value = null;
    error.value = e instanceof Error ? e.message : String(e);
  } finally { loading.value = false; }
}
onMounted(() => load(true));
</script>

<template>
  <main class="viewer" :lang="language === 'vi' ? 'vi' : 'ja'" data-testid="daily-readonly">
    <header class="viewer-head"><div><p class="eyebrow">{{ tr('CONTRACK · DAILY REPORT') }}</p><h1>{{ tr('Daily Report') }}</h1><p class="muted">{{ tr('Chỉ xem báo cáo đã chốt. Nội dung được người lập duyệt trước khi chia sẻ.') }}</p></div>
      <div class="toolbar"><button data-testid="daily-language-toggle" @click="language = language === 'vi' ? 'jp' : 'vi'">{{ language === 'vi' ? '日本語' : 'Tiếng Việt' }}</button><button v-if="canEdit" @click="router.push({ name: 'daily-report' })">{{ tr('Về chuẩn bị') }}</button><button :disabled="loading" @click="load(true)">{{ tr('Tải lại') }}</button></div>
    </header>
    <p v-if="error" class="error" role="alert">{{ tr(error) }}</p>
    <section v-if="history.length" class="selection"><label>{{ tr('Báo cáo đã chốt') }}<select v-model.number="selectedId" :aria-label="tr('Báo cáo đã chốt')" :disabled="loading" @change="load()"><option v-for="report in history" :key="report.id" :value="report.id">{{ report.report_date }} · {{ report.author.username }}{{ report.is_weekly ? ' · ' + tr('Báo cáo tuần') : '' }}</option></select></label></section>
    <p v-if="loading" role="status" class="muted">{{ tr('Đang xử lý…') }}</p>
    <template v-if="presentation && selected">
      <div class="report-meta"><h2>{{ presentation.report_date }}<small v-if="presentation.is_weekly"> · {{ tr("Báo cáo tuần") }}</small></h2><p>{{ tr('Người lập') }}: <strong>{{ selected.author.username }}</strong> · {{ tr('Đã chốt lúc') }} {{ stamp(selected.published_at) }}</p><p>{{ tr('So với bản đã chốt ngày') }} {{ presentation.baseline_date || tr('Chưa có') }}</p></div>
      <ReportPresentation :key="selected.id" :report="presentation" :language="language" />
    </template>
    <p v-else-if="!loading && !error" class="empty">{{ tr('Chưa có báo cáo đã chốt để xem.') }}</p>
  </main>
</template>

<style scoped>
.viewer{min-width:0;max-width:1520px;width:100%;margin:0 auto;padding:28px 32px 64px;color:#243044;font-size:14px}.viewer-head{display:flex;justify-content:space-between;align-items:center;gap:24px;margin-bottom:26px}.eyebrow{font-size:10px;letter-spacing:.17em;font-weight:700;color:#718097;margin:0 0 8px}h1{font-size:30px;letter-spacing:-.04em;line-height:1.2;margin:0 0 8px;font-weight:650}h2{font-size:22px;font-weight:650;margin:0 0 8px}p{margin:6px 0;line-height:1.6}.muted{color:#728096;font-size:12px}.toolbar{display:flex;gap:10px;flex-wrap:wrap}button{border:1px solid #d8dfe9;border-radius:7px;background:white;padding:9px 13px;font-size:12px;font-weight:600;color:#3d4a60;cursor:pointer}button:disabled{opacity:.45;cursor:default}button:hover{background:#f5f7fb}.selection{border:1px solid #e1e6ee;background:#fff;border-radius:10px;padding:16px;margin-bottom:20px}label{display:grid;gap:8px;font-size:12px;font-weight:600;color:#66748b}select{width:100%;max-width:560px;border:1px solid #dbe2ec;border-radius:6px;background:#fff;padding:9px 10px;color:#243044;font-size:13px}button:focus-visible,select:focus{outline:2px solid #9fbae9;outline-offset:2px}.report-meta{margin:24px 0;font-size:12px}.empty{text-align:center;background:#fff;padding:40px 20px;border:1px dashed #d8dfe9;border-radius:10px;color:#728096}.error{padding:12px;border:1px solid #edcfca;border-radius:7px;background:#fff3f1;color:#9a3d30}
@media(max-width:850px){.viewer{padding:20px 14px 48px}.viewer-head{align-items:flex-start;flex-direction:column}}
</style>

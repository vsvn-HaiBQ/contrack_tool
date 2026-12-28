<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { Editorial, Ticket } from "./api";
import { translate, type ReportLanguage } from "./i18n";
import { reportGroups, reportGroupLabels, statusKind, ticketGroup, type ReportGroup } from "./grouping";
import TicketLinks from "./TicketLinks.vue";
import { reportHours, reportPercent } from "./metricFormat";
import "./report-colors.css";

const props = defineProps<{
  tickets: Ticket[];
  editorials: Record<string, Editorial>;
  language: ReportLanguage;
  baselineDate?: string | null;
  reportDate?: string;
  searching?: boolean;
}>();
const emit = defineEmits<{ (event: "toggle-priority", ticket: Ticket): void }>();
const expanded = ref<Record<string, boolean>>({});
const collapsed = ref<Partial<Record<ReportGroup, boolean>>>({ done: true });
watch(() => props.searching, searching => { if (searching) collapsed.value = {}; });
const tr = (message: string) => translate(props.language, message);
const editorial = (ticket: Ticket) => props.editorials[ticket.key];
const isExpanded = (ticket: Ticket) => expanded.value[ticket.key] ?? false;
const toggle = (ticket: Ticket) => { expanded.value[ticket.key] = !isExpanded(ticket); };
const group = (ticket: Ticket) => ticketGroup(ticket, editorial(ticket));
const counts = computed(() => Object.fromEntries(reportGroups.map(name => [name, props.tickets.filter(ticket => group(ticket) === name).length])));
const isCollapsed = (name: ReportGroup) => !!collapsed.value[name];
const priorityLabel = (ticket: Ticket) => `${tr(editorial(ticket)?.pinned ? 'Bỏ ưu tiên confirm' : 'Ưu tiên confirm')} ${ticket.aliases.join(' / ')}`;
function togglePriority(ticket: Ticket) {
  // Preserve the editor state when moving a row between groups.
  expanded.value[ticket.key] = isExpanded(ticket);
  if (!editorial(ticket)?.pinned) collapsed.value.confirm = false;
  emit("toggle-priority", ticket);
}
const progressColumns = computed(() => {
  const names = [...new Set(props.tickets.flatMap(ticket => ticket.stages.map(stage => stage.name)))];
  const order = ["Dev", "Checklist", "Run test", "Test", "Fixbug", "Study & Est"];
  const columns = names.filter(name => props.tickets.some(ticket => ticket.stages.some(stage => stage.name === name &&
    (stage.percent != null || stage.previous_percent != null || name === "Test"))));
  columns.sort((a, b) => order.indexOf(a) - order.indexOf(b));
  if (props.tickets.some(ticket => ticket.percent != null || ticket.previous_percent != null)) columns.push("__total");
  return columns;
});
const colspan = computed(() => 9 + progressColumns.value.length);
const progressCount = (ticket: Ticket, name: string) => name === "__total" ? 1 : ticket.stages.filter(stage => stage.name === name).length;
const progress = (ticket: Ticket, name: string) => name === "__total" ? ticket : progressCount(ticket, name) === 1 ? ticket.stages.find(stage => stage.name === name) : undefined;
const percent = (value: number | null | undefined) => reportPercent(value, props.language);
const hours = (value: number | null | undefined) => reportHours(value, props.language);
const delta = (value: number | null | undefined) => value == null ? tr("Chưa có số để so sánh") : `${Math.round(value) > 0 ? "+" : ""}${Math.round(value)} ${props.language === "vi" ? "điểm %" : "ポイント"}`;
const summary = (ticket: Ticket) => editorial(ticket)?.[props.language === "vi" ? "summary_vi" : "summary_jp"] || "";
const comparisonNames = computed(() => [...new Set(props.tickets.flatMap(ticket => ticket.stages.map(stage => stage.name))), "__total"]);
const comparisons = (ticket: Ticket) => comparisonNames.value
  .map(name => ({ name, value: progress(ticket, name) }))
  .filter(item => item.value && [item.value.previous_percent, item.value.percent, item.value.previous_spent, item.value.spent].some(value => value != null));
</script>

<template>
  <div class="report-table-scroll" data-testid="ticket-report-table">
    <table class="report-table" :aria-label="tr('Tiến độ & nội dung báo cáo')" :style="{ minWidth: `${974 + progressColumns.length * 128}px` }">
      <caption>{{ tr('Bấm sao để đưa ticket vào nhóm Ưu tiên confirm.') }}</caption>
      <colgroup>
        <col style="width:42px" /><col style="width:44px" /><col style="width:82px" /><col style="width:82px" />
        <col /><col style="width:106px" /><col style="width:94px" />
        <col v-for="name in progressColumns" :key="name" style="width:128px" />
        <col style="width:210px" /><col style="width:88px" />
      </colgroup>
      <thead>
        <tr>
          <th scope="col" class="priority-col" :aria-label="tr('Ưu tiên')"><span aria-hidden="true">★</span></th>
          <th scope="col" class="row-number">{{ tr('STT') }}</th>
          <th scope="col">VSJP</th><th scope="col">VSVN</th>
          <th scope="col">{{ tr('Tiêu đề') }}</th>
          <th scope="col">{{ tr('Phụ trách') }}</th>
          <th scope="col">{{ tr('Trạng thái') }}</th>
          <th v-for="name in progressColumns" :key="name" scope="col" class="progress-column">
            {{ name === '__total' ? tr('Tiến độ chung') : tr(name) }} (%)
            <span class="column-hint">{{ tr('Trước → Hiện tại') }}</span>
          </th>
          <th scope="col">{{ tr('Nội dung báo cáo') }}</th>
          <th scope="col" class="action-col">{{ tr('Chi tiết') }}</th>
        </tr>
      </thead>
      <tbody v-for="(ticket, index) in tickets" :key="ticket.key" class="ticket-record" :data-ticket-key="ticket.key" :data-report-group="group(ticket)">
        <tr v-if="index === 0 || group(ticket) !== group(tickets[index - 1])" class="report-group-row dr-tone" :data-report-group="group(ticket)" :data-report-tone="group(ticket)">
          <th :colspan="colspan" scope="rowgroup">
            <button type="button" class="group-toggle" :aria-expanded="!isCollapsed(group(ticket))" @click="collapsed[group(ticket)] = !isCollapsed(group(ticket))">
              <span aria-hidden="true">{{ isCollapsed(group(ticket)) ? '▸' : '▾' }}</span>
              {{ tr(reportGroupLabels[group(ticket)]) }} <span class="group-count">{{ counts[group(ticket)] }}</span>
            </button>
          </th>
        </tr>
        <tr v-show="!isCollapsed(group(ticket))" class="ticket-summary" :class="{ pinned: editorial(ticket)?.pinned, expanded: isExpanded(ticket) }">
          <td class="priority-col"><button type="button" class="ticket-star" :class="{ selected: editorial(ticket)?.pinned }" :aria-pressed="!!editorial(ticket)?.pinned" :aria-label="priorityLabel(ticket)" :title="priorityLabel(ticket)" @click.stop="togglePriority(ticket)"><span aria-hidden="true">{{ editorial(ticket)?.pinned ? '★' : '☆' }}</span></button></td>
          <th scope="row" class="row-number">{{ index + 1 }}</th>
          <td class="ticket-code"><TicketLinks :aliases="ticket.aliases" side="JP" :language="language" /></td>
          <td class="ticket-code"><TicketLinks :aliases="ticket.aliases" side="VN" :language="language" /></td>
          <td class="title-cell">
            <button type="button" class="ticket-title" :aria-expanded="isExpanded(ticket)" :aria-controls="`ticket-details-${ticket.key}`" :title="ticket.title" @click="toggle(ticket)">{{ ticket.title || tr('(Chưa có tiêu đề)') }}</button>
            <span v-if="ticket.group" class="cell-note">{{ ticket.group }}</span>
            <span v-if="editorial(ticket)?.pinned" class="pin-label dr-tone" data-report-tone="confirm">{{ tr('Ưu tiên confirm') }}</span>
          </td>
          <td class="assignee-cell">{{ ticket.assignee || '—' }}</td>
          <td><span class="status-label dr-tone" :data-report-tone="ticket.status ? statusKind(ticket.status) : 'neutral'">{{ ticket.status || '—' }}</span></td>
          <td v-for="name in progressColumns" :key="name" class="progress-column" :data-phase="name">
            <template v-if="progressCount(ticket, name) > 1"><span class="cell-note">{{ progressCount(ticket, name) }} {{ tr('công việc') }}</span><span class="cell-note">{{ tr('Xem chi tiết') }}</span></template>
            <template v-else>
            <span class="progress-values" :title="`${percent(progress(ticket, name)?.previous_percent)} → ${percent(progress(ticket, name)?.percent)}`">{{ percent(progress(ticket, name)?.previous_percent) }} → <strong>{{ percent(progress(ticket, name)?.percent) }}</strong></span>
            <span class="progress-delta" :class="{ positive: (progress(ticket, name)?.delta ?? 0) > 0 }">{{ delta(progress(ticket, name)?.delta) }}</span>
            </template>
          </td>
          <td class="summary-cell">
            <div v-if="comparisons(ticket).length" class="report-comparison">
              <span class="comparison-dates">{{ tr('Trước → Hiện tại') }}<br />{{ baselineDate || '—' }} → {{ reportDate }}</span>
              <span v-for="item in comparisons(ticket)" :key="item.name" class="comparison-phase">{{ item.name === '__total' ? tr('Tiến độ chung') : tr(item.name) }}:<template v-if="item.value?.previous_percent != null || item.value?.percent != null">{{ ' ' }}{{ percent(item.value?.previous_percent) }} → <strong>{{ percent(item.value?.percent) }}</strong></template><span v-if="item.value?.previous_spent != null || item.value?.spent != null" class="comparison-spent">{{ tr('Spent') }}: {{ hours(item.value?.previous_spent) }} → <strong>{{ hours(item.value?.spent) }}</strong></span></span>
            </div>
            <span v-if="summary(ticket)" class="summary-preview">{{ summary(ticket) }}</span>
            <span v-else class="cell-note">{{ tr('Chưa có tóm tắt') }}</span>
            <span class="review-label dr-tone" :data-report-tone="editorial(ticket)?.approved ? 'done' : 'pending'" :class="{ approved: editorial(ticket)?.approved }">{{ tr(editorial(ticket)?.approved ? 'Đã duyệt' : 'Chưa duyệt') }}</span>
          </td>
          <td class="action-col"><button type="button" class="ticket-toggle" :aria-expanded="isExpanded(ticket)" :aria-controls="`ticket-details-${ticket.key}`" :aria-label="`${tr(isExpanded(ticket) ? 'Thu gọn' : 'Chi tiết')} ${ticket.aliases.join(' / ')}`" @click="toggle(ticket)">{{ tr(isExpanded(ticket) ? 'Thu gọn' : 'Chi tiết') }} <span aria-hidden="true">{{ isExpanded(ticket) ? '−' : '+' }}</span></button></td>
        </tr>
        <tr v-if="isExpanded(ticket) && !isCollapsed(group(ticket))" :id="`ticket-details-${ticket.key}`" class="ticket-editor">
          <td :colspan="colspan"><slot name="detail" :ticket="ticket" /></td>
        </tr>
      </tbody>
      <tbody v-if="!tickets.length"><tr><td :colspan="colspan" class="no-matches">{{ tr('Không có ticket phù hợp') }}</td></tr></tbody>
    </table>
  </div>
</template>

<style scoped>
.report-table-scroll{min-width:0;max-width:100%;width:100%;overflow:auto;max-height:78vh;border:1px solid #dfe5ed;border-radius:10px;background:#fff}
.report-table{width:100%;border-collapse:separate;border-spacing:0;table-layout:fixed;text-align:left;font-size:12px;color:#33435c}
caption{text-align:left;padding:10px 13px;color:#718198;font-size:11px;background:#fff}
thead th{position:sticky;top:0;z-index:2;background:#f4f7fb;font-size:11px;font-weight:650;color:#566680;padding:13px 10px;border-bottom:1px solid #d9e1ed;border-right:1px solid #e6ebf3;vertical-align:middle}
.ticket-summary>td,.ticket-summary>th{padding:13px 10px;border-bottom:1px solid #e3e9f1;border-right:1px solid #edf1f6;vertical-align:top;overflow-wrap:anywhere;background:#fff}
.ticket-record:nth-of-type(even)>.ticket-summary>td,.ticket-record:nth-of-type(even)>.ticket-summary>th{background:#fafbfd}
.ticket-summary.pinned>td,.ticket-summary.pinned>th{background:#faf7ff}.ticket-summary.expanded>td,.ticket-summary.expanded>th{border-bottom-color:#d5e0f0}
.priority-col{position:sticky;left:0;z-index:1;text-align:center}.row-number{position:sticky;left:42px;z-index:1;text-align:center;color:#7c8aa0;font-size:12px;font-weight:500}thead .row-number,thead .priority-col{z-index:4}
.ticket-summary>.priority-col{padding:8px 4px}thead .priority-col{color:#6d28d9}.ticket-star{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;padding:0;border:1px solid transparent;border-radius:6px;background:transparent;color:#8794a8;font-size:23px;line-height:1;cursor:pointer}.ticket-star:hover{background:#ede9fe;border-color:#c4b5fd;color:#6d28d9}.ticket-star.selected{color:#6d28d9;background:#ede9fe}.ticket-star:focus-visible,.group-toggle:focus-visible{outline:2px solid #7e9fe2;outline-offset:2px}
.report-group-row>th{padding:0;background:var(--dr-bg);border-bottom:1px solid var(--dr-border);border-left:4px solid var(--dr-ink)}.group-toggle{position:sticky;left:0;display:flex;align-items:center;gap:9px;max-width:calc(100vw - 80px);border:0;background:transparent;color:var(--dr-ink);font-size:12px;font-weight:700;padding:11px 13px;cursor:pointer}.group-count{background:#fff;border:1px solid var(--dr-border);color:var(--dr-ink);border-radius:5px;padding:1px 7px;font-size:11px;font-variant-numeric:tabular-nums}
.action-col{position:sticky;right:0;z-index:1;box-shadow:-1px 0 0 #dfe5ed}thead .action-col{z-index:4}
.ticket-code{font-weight:600;font-size:11px;color:#3e63af;line-height:1.65}.ticket-title{border:0;background:transparent;padding:0;text-align:left;font-size:12px;font-weight:600;line-height:1.55;color:#283c5b;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden;cursor:pointer}.ticket-title:hover{color:#335fcb}.ticket-title:focus-visible,.ticket-toggle:focus-visible{outline:2px solid #9fbae9;outline-offset:3px}
.cell-note,.column-hint{display:block;color:#8190a6;font-size:10px;line-height:1.5;font-weight:400;margin-top:4px}.pin-label{display:inline-block;font-size:10px;color:var(--dr-ink);background:var(--dr-bg);border:1px solid var(--dr-border);border-radius:4px;padding:2px 6px;margin-top:6px}.assignee-cell{font-size:11px;line-height:1.6}
.status-label{display:inline-block;border:1px solid var(--dr-border);border-radius:5px;background:var(--dr-bg);color:var(--dr-ink);padding:3px 7px;font-size:11px;font-weight:650;white-space:normal}
.progress-column{text-align:center}.progress-values{display:block;font-variant-numeric:tabular-nums;white-space:normal;font-size:11px;line-height:1.7;color:#63748f}.progress-values strong{display:inline-block;white-space:nowrap;color:#2d425e;font-weight:650}.progress-delta{display:block;font-size:10px;line-height:1.5;color:#8b97a9;margin-top:4px}.progress-delta.positive{color:#21825f;font-weight:600}
.summary-preview{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;line-height:1.6}.review-label{display:inline-block;margin-top:7px;padding:1px 5px;border:1px solid var(--dr-border);border-radius:4px;background:var(--dr-bg);font-size:10px;color:var(--dr-ink)}
.report-comparison{margin-bottom:8px;padding-bottom:8px;border-bottom:1px solid #e3e9f1;font-size:11px;line-height:1.65;font-variant-numeric:tabular-nums}.comparison-dates{display:block;color:#718198;font-size:10px;margin-bottom:4px}.comparison-phase{display:block;color:#475569}.comparison-phase strong{color:#1d4ed8;white-space:nowrap}
.comparison-phase+.comparison-phase{margin-top:5px}.comparison-spent{display:block;color:#64748b;font-size:10px}
.ticket-toggle{display:flex;align-items:center;justify-content:center;gap:5px;border:1px solid #dae3ef;border-radius:6px;background:white;color:#43618d;padding:6px 7px;font-size:10px;white-space:nowrap;cursor:pointer;width:100%}.ticket-toggle:hover{background:#eff4fc}
.ticket-editor>td{padding:0;border-bottom:1px solid #d5dfed;background:#f8faff}.no-matches{text-align:center;padding:32px;color:#7a879a}
</style>

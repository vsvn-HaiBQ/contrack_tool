<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { Editorial, Ticket } from "./api";
import { translate, type ReportLanguage } from "./i18n";
import { reportGroups, reportGroupLabels, statusKind, ticketGroup, type ReportGroup } from "./grouping";

const props = defineProps<{
  tickets: Ticket[];
  editorials: Record<string, Editorial>;
  language: ReportLanguage;
  searching?: boolean;
}>();
const emit = defineEmits<{ (event: "toggle-priority", ticket: Ticket): void }>();
const expanded = ref<Record<string, boolean>>({});
const collapsed = ref<Partial<Record<ReportGroup, boolean>>>({ done: true });
watch(() => props.searching, searching => { if (searching) collapsed.value = {}; });
const tr = (message: string) => translate(props.language, message);
const editorial = (ticket: Ticket) => props.editorials[ticket.key];
const isExpanded = (ticket: Ticket) => expanded.value[ticket.key] ?? Boolean(editorial(ticket)?.pinned);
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
const codes = (ticket: Ticket, side: string) => ticket.aliases.filter(a => a.startsWith(`${side}:`)).map(a => `#${a.split(":")[1]}`).join(" / ") || "—";
const progressColumns = computed(() => {
  const names = [...new Set(props.tickets.flatMap(ticket => ticket.stages.map(stage => stage.name)))];
  const order = ["Dev", "Checklist", "Run test", "Test", "Fixbug", "Study & Est"];
  const columns = names.filter(name => props.tickets.some(ticket => ticket.stages.some(stage => stage.name === name &&
    (stage.percent != null || stage.previous_percent != null || name === "Test"))));
  columns.sort((a, b) => order.indexOf(a) - order.indexOf(b));
  if (props.tickets.some(ticket => ticket.percent != null || ticket.previous_percent != null)) columns.push("__total");
  return columns;
});
const colspan = computed(() => 10 + progressColumns.value.length);
const progressCount = (ticket: Ticket, name: string) => name === "__total" ? 1 : ticket.stages.filter(stage => stage.name === name).length;
const progress = (ticket: Ticket, name: string) => name === "__total" ? ticket : progressCount(ticket, name) === 1 ? ticket.stages.find(stage => stage.name === name) : undefined;
const percent = (value: number | null | undefined) => value == null ? "—" : `${new Intl.NumberFormat(props.language === "jp" ? "ja-JP" : "vi-VN", { maximumFractionDigits: 2 }).format(value)}%`;
const delta = (value: number | null | undefined) => value == null ? tr("Chưa có số để so sánh") : `${value > 0 ? "+" : ""}${value} ${props.language === "vi" ? "điểm %" : "ポイント"}`;
const summary = (ticket: Ticket) => editorial(ticket)?.[props.language === "vi" ? "summary_vi" : "summary_jp"] || "";
</script>

<template>
  <div class="report-table-scroll" data-testid="ticket-report-table">
    <table class="report-table" :aria-label="tr('Tiến độ & nội dung báo cáo')" :style="{ minWidth: `${1102 + progressColumns.length * 128}px` }">
      <caption>{{ tr('Bấm sao để đưa ticket vào nhóm Ưu tiên confirm.') }}</caption>
      <colgroup>
        <col style="width:42px" /><col style="width:44px" /><col style="width:82px" /><col style="width:82px" />
        <col /><col style="width:106px" /><col style="width:94px" />
        <col v-for="name in progressColumns" :key="name" style="width:128px" />
        <col style="width:128px" /><col style="width:210px" /><col style="width:88px" />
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
          <th scope="col">{{ tr('Thay đổi') }}</th>
          <th scope="col">{{ tr('Nội dung báo cáo') }}</th>
          <th scope="col" class="action-col">{{ tr('Chi tiết') }}</th>
        </tr>
      </thead>
      <tbody v-for="(ticket, index) in tickets" :key="ticket.key" class="ticket-record" :data-ticket-key="ticket.key" :data-report-group="group(ticket)">
        <tr v-if="index === 0 || group(ticket) !== group(tickets[index - 1])" class="report-group-row" :data-report-group="group(ticket)">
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
          <td class="ticket-code">{{ codes(ticket, 'JP') }}</td>
          <td class="ticket-code">{{ codes(ticket, 'VN') }}</td>
          <td class="title-cell">
            <button type="button" class="ticket-title" :aria-expanded="isExpanded(ticket)" :aria-controls="`ticket-details-${ticket.key}`" :title="ticket.title" @click="toggle(ticket)">{{ ticket.title || tr('(Chưa có tiêu đề)') }}</button>
            <span v-if="ticket.group" class="cell-note">{{ ticket.group }}</span>
            <span v-if="editorial(ticket)?.pinned" class="pin-label">{{ tr('Ưu tiên confirm') }}</span>
          </td>
          <td class="assignee-cell">{{ ticket.assignee || '—' }}</td>
          <td><span class="status-label" :class="{ pending: statusKind(ticket.status) === 'pending' }">{{ ticket.status || '—' }}</span></td>
          <td v-for="name in progressColumns" :key="name" class="progress-column" :data-phase="name">
            <template v-if="progressCount(ticket, name) > 1"><span class="cell-note">{{ progressCount(ticket, name) }} {{ tr('công việc') }}</span><span class="cell-note">{{ tr('Xem chi tiết') }}</span></template>
            <template v-else>
            <span class="progress-values" :title="`${progress(ticket, name)?.previous_percent ?? '—'}% → ${progress(ticket, name)?.percent ?? '—'}%`">{{ percent(progress(ticket, name)?.previous_percent) }} → <strong>{{ percent(progress(ticket, name)?.percent) }}</strong></span>
            <span class="progress-delta" :class="{ positive: (progress(ticket, name)?.delta ?? 0) > 0 }">{{ delta(progress(ticket, name)?.delta) }}</span>
            </template>
          </td>
          <td class="update-cell">{{ tr(ticket.update_state || 'Chưa có bản so sánh') }}</td>
          <td class="summary-cell">
            <span v-if="summary(ticket)" class="summary-preview">{{ summary(ticket) }}</span>
            <span v-else class="cell-note">{{ tr('Chưa có tóm tắt') }}</span>
            <span class="review-label" :class="{ approved: editorial(ticket)?.approved }">{{ tr(editorial(ticket)?.approved ? 'Đã duyệt' : 'Chưa duyệt') }}</span>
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
.ticket-summary.pinned>td,.ticket-summary.pinned>th{background:#fffcf4}.ticket-summary.expanded>td,.ticket-summary.expanded>th{border-bottom-color:#d5e0f0}
.priority-col{position:sticky;left:0;z-index:1;text-align:center}.row-number{position:sticky;left:42px;z-index:1;text-align:center;color:#7c8aa0;font-size:12px;font-weight:500}thead .row-number,thead .priority-col{z-index:4}
.ticket-summary>.priority-col{padding:8px 4px}.ticket-star{display:inline-flex;align-items:center;justify-content:center;width:32px;height:32px;padding:0;border:1px solid transparent;border-radius:6px;background:transparent;color:#8794a8;font-size:23px;line-height:1;cursor:pointer}.ticket-star:hover{background:#fff0c7;border-color:#e9d190;color:#a67614}.ticket-star.selected{color:#b17c12;background:#fff2c9}.ticket-star:focus-visible,.group-toggle:focus-visible{outline:2px solid #7e9fe2;outline-offset:2px}
.report-group-row>th{padding:0;background:#eef3fa;border-bottom:1px solid #d9e1ed}.report-group-row[data-report-group=confirm]>th{background:#fff6dd}.group-toggle{position:sticky;left:0;display:flex;align-items:center;gap:9px;max-width:calc(100vw - 80px);border:0;background:transparent;color:#405776;font-size:12px;font-weight:650;padding:11px 13px;cursor:pointer}.group-count{background:#fff;border:1px solid #dfe5ed;border-radius:5px;padding:1px 7px;font-size:11px;font-variant-numeric:tabular-nums}
.action-col{position:sticky;right:0;z-index:1;box-shadow:-1px 0 0 #dfe5ed}thead .action-col{z-index:4}
.ticket-code{font-weight:600;font-size:11px;color:#3e63af;line-height:1.65}.ticket-title{border:0;background:transparent;padding:0;text-align:left;font-size:12px;font-weight:600;line-height:1.55;color:#283c5b;display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden;cursor:pointer}.ticket-title:hover{color:#335fcb}.ticket-title:focus-visible,.ticket-toggle:focus-visible{outline:2px solid #9fbae9;outline-offset:3px}
.cell-note,.column-hint{display:block;color:#8190a6;font-size:10px;line-height:1.5;font-weight:400;margin-top:4px}.pin-label{display:inline-block;font-size:10px;color:#97701f;background:#fff0c7;border-radius:4px;padding:2px 6px;margin-top:6px}.assignee-cell{font-size:11px;line-height:1.6}
.status-label{display:inline-block;border-radius:5px;background:#edf2f9;padding:3px 7px;font-size:10px;font-weight:600;white-space:normal}.status-label.pending{background:#fff0c9;color:#916112}
.progress-column{text-align:center}.progress-values{display:block;font-variant-numeric:tabular-nums;white-space:nowrap;font-size:11px;line-height:1.7;color:#63748f}.progress-values strong{color:#2d425e;font-weight:650}.progress-delta{display:block;font-size:10px;line-height:1.5;color:#8b97a9;margin-top:4px}.progress-delta.positive{color:#21825f;font-weight:600}.update-cell{font-size:11px;line-height:1.6;color:#718198}
.summary-preview{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden;line-height:1.6}.review-label{display:inline-block;margin-top:7px;font-size:10px;color:#8b95a4}.review-label.approved{color:#267756}
.ticket-toggle{display:flex;align-items:center;justify-content:center;gap:5px;border:1px solid #dae3ef;border-radius:6px;background:white;color:#43618d;padding:6px 7px;font-size:10px;white-space:nowrap;cursor:pointer;width:100%}.ticket-toggle:hover{background:#eff4fc}
.ticket-editor>td{padding:0;border-bottom:1px solid #d5dfed;background:#f8faff}.no-matches{text-align:center;padding:32px;color:#7a879a}
</style>

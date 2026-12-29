<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { MemberWorkItem } from "./api";
import { translate, type ReportLanguage } from "./i18n";
import { reportHours, reportHoursDelta, reportPercent } from "./metricFormat";
import { statusKind } from "./grouping";
import { summarizeMemberTickets, type MemberTicketSummary } from "./memberTicketSummary";
import TicketLinks from "./TicketLinks.vue";
import "./report-colors.css";

const props = defineProps<{ items: MemberWorkItem[]; language: ReportLanguage; reportDate: string; baselineDate?: string | null }>();
const search = ref("");
const status = ref("all");
const expanded = ref<Record<string, boolean>>({});
watch(() => props.reportDate, () => { expanded.value = {}; });
const tr = (value: string) => translate(props.language, value);
const states = ["in_progress", "pending", "uncompared"] as const;
const labels = { in_progress: "In progress", pending: "Pending", uncompared: "Chưa đủ dữ liệu so sánh" };
const tones = { in_progress: "active", pending: "pending", uncompared: "new" };
const summaries = computed(() => summarizeMemberTickets(props.items));
const members = computed(() => new Set(props.items.map(item => item.assignee).filter(Boolean)).size);
const total = (state: string) => summaries.value.filter(ticket => ticket.status === state).length;
const isExpanded = (ticket: MemberTicketSummary) => !!expanded.value[ticket.key];
const tasks = (ticket: MemberTicketSummary) => [...ticket.items].sort((a, b) => states.indexOf(a.status) - states.indexOf(b.status));
const rows = computed(() => {
  const query = search.value.trim().toLocaleLowerCase();
  const collator = new Intl.Collator(props.language === "vi" ? "vi-VN" : "ja-JP", { numeric: true });
  return summaries.value.filter(ticket => {
    if (status.value !== "all" && ticket.status !== status.value) return false;
    return !query || ticket.items.some(item => [item.assignee, item.ticket_title, item.task_name, item.task_story, ...item.aliases].join(" ").toLocaleLowerCase().includes(query));
  }).sort((a, b) => {
    const memberOrder = a.assignee == null ? (b.assignee == null ? 0 : 1) : b.assignee == null ? -1 : collator.compare(a.assignee, b.assignee);
    return memberOrder || states.indexOf(a.status) - states.indexOf(b.status);
  });
});
</script>

<template>
  <div class="member-work" data-testid="member-work-view">
    <div class="member-intro"><div><h2>{{ tr('Công việc theo member') }} · {{ reportDate }}</h2><p>{{ tr('So với bản đã chốt ngày') }} <strong>{{ baselineDate || tr('Chưa có') }}</strong></p></div>
      <div class="member-filters"><input v-model="search" type="search" :aria-label="tr('Tìm member hoặc task')" :placeholder="tr('Tìm member, ticket, task…')" /><select v-model="status" :aria-label="tr('Lọc nhịp cập nhật')"><option value="all">{{ tr('Tất cả phân công') }}</option><option v-for="state in states" :key="state" :value="state">{{ tr(labels[state]) }}</option></select></div>
    </div>
    <p class="member-rule">{{ tr('Mỗi dòng là một ticket lớn của member. Có task đổi Spent/%: In progress; tất cả không đổi: Pending. Mở Chi tiết để xem task con.') }}</p>
    <div class="member-totals"><span>{{ tr('Member') }} <strong>{{ members }}</strong></span><span>{{ tr('Ticket theo member') }} <strong>{{ summaries.length }}</strong></span><span v-for="state in states" :key="state" class="dr-tone" :data-report-tone="tones[state]">{{ tr(labels[state]) }} <strong>{{ total(state) }}</strong></span></div>

    <div v-if="rows.length" class="member-table-scroll">
      <table class="member-overview" data-testid="member-ticket-overview" :aria-label="tr('Công việc theo member')">
        <thead><tr><th>{{ tr('STT') }}</th><th>{{ tr('Member') }}</th><th>{{ tr('Ticket lớn') }}</th><th class="task-total">{{ tr('Task được giao') }}</th><th>{{ tr('Tổng hợp') }}</th><th>{{ tr('Chi tiết') }}</th></tr></thead>
        <tbody v-for="(ticket, index) in rows" :key="ticket.key" class="member-ticket" :data-member="ticket.assignee || '__unassigned'" :data-ticket-key="ticket.ticketKey">
          <tr class="member-summary" :class="{ expanded: isExpanded(ticket) }" :data-work-status="ticket.status">
            <td class="number">{{ index + 1 }}</td>
            <th scope="row" class="member-name"><span class="member-avatar" aria-hidden="true">{{ ticket.assignee?.slice(0, 1).toUpperCase() || '?' }}</span><span>{{ ticket.assignee || tr('Chưa có người phụ trách') }}</span></th>
            <td class="work-ticket"><div class="ticket-codes"><TicketLinks :aliases="ticket.aliases" :language="language" /><span v-if="ticket.ticketStatus" class="source-status dr-tone" :data-report-tone="statusKind(ticket.ticketStatus)">{{ ticket.ticketStatus }}</span></div><p :title="ticket.title || ''">{{ ticket.title || tr('(Chưa có tiêu đề)') }}</p></td>
            <td class="task-total" :title="ticket.taskCount ? tr('Task được giao') : tr('Ticket chưa có task con')">{{ ticket.taskCount || '—' }}</td>
            <td class="ticket-summary-state"><span class="work-status dr-tone" :data-report-tone="tones[ticket.status]">{{ tr(labels[ticket.status]) }}</span><div v-if="ticket.taskCount" class="task-counts"><span v-for="state in states.filter(state => ticket.counts[state])" :key="state" class="dr-tone" :data-report-tone="tones[state]">{{ ticket.counts[state] }} {{ tr(labels[state]) }}</span></div></td>
            <td class="action"><button type="button" class="member-toggle" :aria-expanded="isExpanded(ticket)" :aria-controls="`member-ticket-details-${index}`" :aria-label="`${tr(isExpanded(ticket) ? 'Thu gọn' : 'Chi tiết')} ${ticket.assignee || tr('Chưa có người phụ trách')} · ${ticket.aliases.join(' / ')}`" @click="expanded[ticket.key] = !isExpanded(ticket)">{{ tr(isExpanded(ticket) ? 'Thu gọn' : 'Chi tiết') }} <span aria-hidden="true">{{ isExpanded(ticket) ? '−' : '+' }}</span></button></td>
          </tr>
          <tr v-if="isExpanded(ticket)" :id="`member-ticket-details-${index}`" class="member-detail-row"><td colspan="6"><div class="member-detail">
            <h3>{{ tr('Chi tiết task được giao') }} · {{ ticket.assignee || tr('Chưa có người phụ trách') }}</h3>
            <table class="member-task-table" :aria-label="`${tr('Chi tiết task được giao')}: ${ticket.aliases.join(' / ')}`">
              <thead><tr><th>{{ tr('STT') }}</th><th>{{ tr('Công việc') }}</th><th>{{ tr('Nhịp cập nhật') }}</th><th>% · {{ tr('Trước → Hiện tại') }}</th><th>{{ tr('Spent trước → hiện tại') }}</th></tr></thead>
              <tbody><tr v-for="(item, taskIndex) in tasks(ticket)" :key="item.key" :data-work-key="item.key" :data-work-status="item.status">
                <td class="number">{{ taskIndex + 1 }}</td>
                <td class="work-name"><strong>{{ item.task_name || tr('(Chưa có tiêu đề)') }}</strong><p v-if="item.task_story && item.task_story !== item.task_name">{{ item.task_story }}</p><span v-if="item.kind === 'ticket'" class="assignment-note">{{ tr('Ticket chưa có task con') }}</span><span v-else-if="item.assignment_source === 'ticket'" class="assignment-note">{{ tr('Người phụ trách theo ticket') }}</span><span v-if="!item.metrics.length" class="assignment-note">{{ item.phases.map(tr).join(' · ') }} · {{ tr('Chưa có số liệu % / Spent') }}</span></td>
                <td><span class="work-status dr-tone" :data-report-tone="tones[item.status]">{{ tr(labels[item.status]) }}</span></td>
                <td class="work-metrics"><div v-for="metric in item.metrics" :key="metric.key" :class="{ changed: metric.percent_changed }"><small>{{ tr(metric.name) }}</small><span>{{ reportPercent(metric.previous_percent, language) }} → <strong>{{ reportPercent(metric.percent, language) }}</strong></span></div><span v-if="!item.metrics.length">—</span></td>
                <td class="work-metrics"><div v-for="metric in item.metrics" :key="metric.key" :class="{ changed: metric.spent_changed }"><small>{{ tr(metric.name) }}</small><span>{{ reportHours(metric.previous_spent, language) }} → <strong>{{ reportHours(metric.spent, language) }}</strong></span><small v-if="metric.spent_delta != null">{{ reportHoursDelta(metric.spent_delta, language) }}</small></div><span v-if="!item.metrics.length">—</span></td>
              </tr></tbody>
            </table>
          </div></td></tr>
        </tbody>
      </table>
    </div>
    <p v-else class="member-empty">{{ tr(items.length ? 'Không có phân công phù hợp bộ lọc.' : 'Chưa có dữ liệu phân công. Nhập tiến độ để xem công việc theo member.') }}</p>
  </div>
</template>

<style scoped>
.member-work{min-width:0;color:#334155;font-size:13px}.member-intro{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:12px 0}.member-intro h2{font-size:16px;margin:0;font-weight:650}.member-intro p,.member-rule{font-size:11px;color:#64748b;line-height:1.6;margin:5px 0}.member-filters{display:flex;gap:8px;flex-wrap:wrap;min-width:0}.member-filters input,.member-filters select{padding:8px 10px;border:1px solid #dbe3ee;border-radius:6px;background:#fff;color:#334155;font-size:12px;max-width:100%;min-width:0}.member-filters input{width:230px}.member-filters input:focus,.member-filters select:focus,.member-toggle:focus-visible{outline:2px solid #93c5fd;outline-offset:1px}.member-totals{display:flex;gap:6px;flex-wrap:wrap;margin:12px 0 14px}.member-totals>span{display:inline-flex;align-items:center;gap:8px;border:1px solid #dbe3ee;border-radius:6px;background:#fff;padding:5px 9px;font-size:11px}.member-totals>.dr-tone,.work-status,.source-status{background:var(--dr-bg);border:1px solid var(--dr-border);color:var(--dr-ink)}.member-totals strong{font-size:13px}.member-table-scroll{overflow:auto;border:1px solid #dbe3ee;border-radius:9px;background:#fff}table{width:100%;border-collapse:collapse;text-align:left;font-size:12px}.member-overview{min-width:800px}th,td{padding:10px 12px;border-bottom:1px solid #e9eef5;vertical-align:middle}thead th{background:#f8fafc;font-size:10px;color:#64748b;font-weight:600;white-space:nowrap}.number{width:32px;color:#94a3b8}.member-name{width:16%;font-weight:600}.member-avatar{display:inline-grid;place-items:center;width:23px;height:23px;margin-right:7px;border-radius:6px;background:#e0e7ff;color:#4338ca;font-size:11px;vertical-align:middle}.work-ticket{width:36%;min-width:190px}.ticket-codes{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.work-ticket p{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:1;overflow:hidden;margin:5px 0 0;line-height:1.5;color:#475569;font-size:11px}.task-total{text-align:center;white-space:nowrap}.member-summary>.task-total{font-size:14px;font-weight:650}.ticket-summary-state{min-width:160px}.task-counts{display:flex;gap:8px;flex-wrap:wrap;margin-top:5px;font-size:10px}.task-counts .dr-tone{color:var(--dr-ink)}.work-status,.source-status{display:inline-block;padding:3px 7px;border-radius:5px;font-size:10px;font-weight:600;white-space:nowrap}.source-status{padding:2px 5px;font-size:9px}.action{width:86px}.member-toggle{display:inline-flex;align-items:center;justify-content:center;gap:7px;padding:6px 8px;border:1px solid #dbe3ee;border-radius:6px;background:#fff;color:#43618d;font-size:11px;font-weight:600;white-space:nowrap;cursor:pointer}.member-toggle:hover{background:#eff6ff}.member-summary.expanded>td,.member-summary.expanded>th{background:#f8fbff}.member-detail-row>td{padding:0;background:#f8fafc}.member-detail{padding:12px 16px 16px}.member-detail h3{font-size:12px;font-weight:650;color:#475569;margin:0 0 10px}.member-task-table{background:#fff;border:1px solid #e2e8f0}.member-task-table th,.member-task-table td{vertical-align:top;padding:10px}.work-name{width:36%;min-width:180px}.work-name>strong{font-weight:600;line-height:1.6}.work-name p{margin:5px 0;font-size:11px;color:#64748b;line-height:1.5}.assignment-note{display:block;color:#64748b;font-size:10px;margin-top:6px}.work-metrics{min-width:145px;font-variant-numeric:tabular-nums}.work-metrics>div{padding:4px 6px;border-radius:4px;margin-bottom:5px}.work-metrics>div.changed{background:#eff6ff;color:#1d4ed8}.work-metrics small{display:block;color:#64748b;font-size:10px;margin-bottom:3px}.work-metrics span{white-space:nowrap}.work-metrics strong{font-weight:650}.member-empty{text-align:center;padding:26px 16px;border:1px dashed #cbd5e1;border-radius:8px;color:#64748b}.member-ticket:last-child>.member-summary:last-child>td,.member-ticket:last-child>.member-summary:last-child>th{border-bottom:0}
@media(max-width:700px){.member-intro{align-items:flex-start}.member-filters{width:100%}.member-filters input{width:100%;flex:1 1 160px}.member-filters select{flex:1 1 150px}.member-rule{font-size:10px}.member-detail{padding:10px}}
</style>

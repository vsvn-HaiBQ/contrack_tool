<script setup lang="ts">
import { computed, ref } from "vue";
import type { MemberWorkItem } from "./api";
import { translate, type ReportLanguage } from "./i18n";
import { reportHours, reportHoursDelta, reportPercent } from "./metricFormat";
import { statusKind } from "./grouping";
import TicketLinks from "./TicketLinks.vue";
import "./report-colors.css";

const props = defineProps<{ items: MemberWorkItem[]; language: ReportLanguage; reportDate: string; baselineDate?: string | null }>();
const search = ref("");
const status = ref("all");
const tr = (value: string) => translate(props.language, value);
const states = ["in_progress", "pending", "uncompared"] as const;
const labels = { in_progress: "In progress", pending: "Pending", uncompared: "Chưa đủ dữ liệu so sánh" };
const tones = { in_progress: "active", pending: "pending", uncompared: "new" };
const count = (items: MemberWorkItem[], state: string) => items.filter(item => item.status === state).length;
const members = computed(() => new Set(props.items.map(item => item.assignee).filter(Boolean)).size);
const groups = computed(() => {
  const query = search.value.trim().toLocaleLowerCase();
  const byMember = new Map<string, { name: string | null; items: MemberWorkItem[] }>();
  for (const item of props.items) {
    if (status.value !== "all" && item.status !== status.value) continue;
    if (query && ![item.assignee, item.ticket_title, item.task_name, item.task_story, ...item.aliases].join(" ").toLocaleLowerCase().includes(query)) continue;
    const key = item.assignee || "";
    if (!byMember.has(key)) byMember.set(key, { name: item.assignee, items: [] });
    byMember.get(key)!.items.push(item);
  }
  const collator = new Intl.Collator(props.language === "vi" ? "vi-VN" : "ja-JP", { numeric: true });
  return [...byMember.values()].sort((a, b) => a.name == null ? 1 : b.name == null ? -1 : collator.compare(a.name, b.name))
    .map(group => ({ ...group, items: group.items.sort((a, b) => states.indexOf(a.status) - states.indexOf(b.status)) }));
});
</script>

<template>
  <div class="member-work" data-testid="member-work-view">
    <div class="member-intro"><div><h2>{{ tr('Công việc theo member') }} · {{ reportDate }}</h2><p>{{ tr('So với bản đã chốt ngày') }} <strong>{{ baselineDate || tr('Chưa có') }}</strong></p></div>
      <div class="member-filters"><input v-model="search" type="search" :aria-label="tr('Tìm member hoặc task')" :placeholder="tr('Tìm member, ticket, task…')" /><select v-model="status" :aria-label="tr('Lọc nhịp cập nhật')"><option value="all">{{ tr('Tất cả phân công') }}</option><option v-for="state in states" :key="state" :value="state">{{ tr(labels[state]) }}</option></select></div>
    </div>
    <p class="member-rule">{{ tr('In progress khi Spent hoặc % thay đổi so với mốc; Pending khi không đổi. Đây là nhịp cập nhật số liệu, khác trạng thái ticket gốc.') }}</p>
    <div class="member-totals"><span>{{ tr('Member') }} <strong>{{ members }}</strong></span><span>{{ tr('Phân công') }} <strong>{{ items.length }}</strong></span><span v-for="state in states" :key="state" class="dr-tone" :data-report-tone="tones[state]">{{ tr(labels[state]) }} <strong>{{ count(items, state) }}</strong></span></div>
    <section v-for="group in groups" :key="group.name || '__unassigned'" class="member-card" :data-member="group.name || '__unassigned'">
      <header class="member-card-head"><div class="member-name"><span class="member-avatar" aria-hidden="true">{{ group.name?.slice(0, 1).toUpperCase() || '?' }}</span><div><h3>{{ group.name || tr('Chưa có người phụ trách') }}</h3><p>{{ group.items.length }} {{ tr('phân công') }}</p></div></div><div class="member-counts"><span v-for="state in states.filter(state => count(group.items, state))" :key="state" class="dr-tone" :data-report-tone="tones[state]">{{ tr(labels[state]) }} {{ count(group.items, state) }}</span></div></header>
      <div class="member-table-scroll"><table :aria-label="`${tr('Công việc của member')}: ${group.name || tr('Chưa có người phụ trách')}`">
        <thead><tr><th>{{ tr('STT') }}</th><th>Ticket</th><th>{{ tr('Công việc') }}</th><th>{{ tr('Nhịp cập nhật') }}</th><th>% · {{ tr('Trước → Hiện tại') }}</th><th>{{ tr('Spent trước → hiện tại') }}</th></tr></thead>
        <tbody><tr v-for="(item, index) in group.items" :key="item.key" :data-work-key="item.key" :data-work-status="item.status">
          <td class="number">{{ index + 1 }}</td><td class="work-ticket"><TicketLinks :aliases="item.aliases" :language="language" /><p>{{ item.ticket_title }}</p><span v-if="item.ticket_status" class="source-status dr-tone" :data-report-tone="statusKind(item.ticket_status)">{{ item.ticket_status }}</span></td>
          <td class="work-name"><strong>{{ item.task_name || tr('(Chưa có tiêu đề)') }}</strong><p v-if="item.task_story && item.task_story !== item.task_name">{{ item.task_story }}</p><span v-if="item.kind === 'ticket'" class="assignment-note">{{ tr('Ticket chưa có task con') }}</span><span v-else-if="item.assignment_source === 'ticket'" class="assignment-note">{{ tr('Người phụ trách theo ticket') }}</span><span v-if="!item.metrics.length" class="assignment-note">{{ item.phases.map(tr).join(' · ') }} · {{ tr('Chưa có số liệu % / Spent') }}</span></td>
          <td><span class="work-status dr-tone" :data-report-tone="tones[item.status]">{{ tr(labels[item.status]) }}</span></td>
          <td class="work-metrics"><div v-for="metric in item.metrics" :key="metric.key" :class="{ changed: metric.percent_changed }"><small>{{ tr(metric.name) }}</small><span>{{ reportPercent(metric.previous_percent, language) }} → <strong>{{ reportPercent(metric.percent, language) }}</strong></span></div><span v-if="!item.metrics.length">—</span></td>
          <td class="work-metrics"><div v-for="metric in item.metrics" :key="metric.key" :class="{ changed: metric.spent_changed }"><small>{{ tr(metric.name) }}</small><span>{{ reportHours(metric.previous_spent, language) }} → <strong>{{ reportHours(metric.spent, language) }}</strong></span><small v-if="metric.spent_delta != null">{{ reportHoursDelta(metric.spent_delta, language) }}</small></div><span v-if="!item.metrics.length">—</span></td>
        </tr></tbody>
      </table></div>
    </section>
    <p v-if="!groups.length" class="member-empty">{{ tr(items.length ? 'Không có phân công phù hợp bộ lọc.' : 'Chưa có dữ liệu phân công. Nhập tiến độ để xem công việc theo member.') }}</p>
  </div>
</template>

<style scoped>
.member-work{min-width:0;color:#334155;font-size:13px}.member-intro{display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap;margin:12px 0}.member-intro h2{font-size:16px;margin:0;font-weight:650}.member-intro p,.member-rule{font-size:11px;color:#64748b;line-height:1.6;margin:5px 0}.member-filters{display:flex;gap:8px;flex-wrap:wrap;min-width:0}.member-filters input,.member-filters select{padding:8px 10px;border:1px solid #dbe3ee;border-radius:6px;background:#fff;color:#334155;font-size:12px;max-width:100%;min-width:0}.member-filters input{width:230px}.member-filters input:focus,.member-filters select:focus{outline:2px solid #93c5fd;outline-offset:1px}.member-totals{display:flex;gap:6px;flex-wrap:wrap;margin:12px 0 16px}.member-totals>span,.member-counts>span{display:inline-flex;align-items:center;gap:8px;border:1px solid #dbe3ee;border-radius:6px;background:#fff;padding:5px 9px;font-size:11px}.member-totals>.dr-tone,.member-counts>.dr-tone,.work-status,.source-status{background:var(--dr-bg);border:1px solid var(--dr-border);color:var(--dr-ink)}.member-totals strong{font-size:13px}.member-card{margin:12px 0 18px;border:1px solid #dbe3ee;border-radius:10px;overflow:hidden;background:#fff}.member-card-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:12px 16px;background:#f8fafc;border-bottom:1px solid #e2e8f0}.member-name{display:flex;align-items:center;gap:10px}.member-avatar{display:grid;place-items:center;width:32px;height:32px;border-radius:8px;background:#e0e7ff;color:#4338ca;font-weight:700}.member-name h3{font-size:14px;margin:0;font-weight:650}.member-name p{margin:3px 0 0;font-size:10px;color:#64748b}.member-counts{display:flex;flex-wrap:wrap;gap:5px}.member-table-scroll{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left;min-width:850px;font-size:12px}th,td{padding:12px;border-bottom:1px solid #eef2f7;vertical-align:top}thead th{background:#fff;font-size:10px;color:#64748b;font-weight:600}.number{width:38px;color:#94a3b8}.work-ticket{width:21%;min-width:145px}.work-ticket p,.work-name p{margin:6px 0;line-height:1.55;color:#64748b;font-size:11px}.work-name{width:27%;min-width:170px}.work-name>strong{font-weight:600;line-height:1.6}.assignment-note{display:block;color:#64748b;font-size:10px;margin-top:6px}.work-status,.source-status{display:inline-block;padding:3px 7px;border-radius:5px;font-size:10px;font-weight:600;white-space:nowrap}.work-metrics{min-width:145px;font-variant-numeric:tabular-nums}.work-metrics>div{padding:4px 6px;border-radius:4px;margin-bottom:5px}.work-metrics>div.changed{background:#eff6ff;color:#1d4ed8}.work-metrics small{display:block;color:#64748b;font-size:10px;margin-bottom:3px}.work-metrics span{white-space:nowrap}.work-metrics strong{font-weight:650}.member-empty{text-align:center;padding:32px 16px;border:1px dashed #cbd5e1;border-radius:8px;color:#64748b}.member-card tbody tr:last-child td{border-bottom:0}
@media(max-width:700px){.member-intro{align-items:flex-start}.member-filters{width:100%}.member-filters input{width:100%;flex:1 1 160px}.member-filters select{flex:1 1 150px}.member-card-head{padding:10px 12px}.member-counts>span{padding:3px 6px;font-size:10px}.member-rule{font-size:10px}}
</style>

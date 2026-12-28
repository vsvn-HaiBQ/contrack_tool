<script setup lang="ts">
import type { Stage } from "./api";
import { translate } from "./i18n";
import { reportHours, reportHoursDelta, reportPercent } from "./metricFormat";
const props = withDefaults(defineProps<{ ticket: { stages: Stage[] } & Partial<Stage>; language: "vi" | "jp"; showTotal?: boolean }>(), { showTotal: true });
const val = (value: unknown) => value === null || value === undefined || value === "" ? "—" : String(value);
const pct = (value: number | null | undefined) => reportPercent(value, props.language);
const hours = (value: number | null | undefined) => reportHours(value, props.language);
const spentDelta = (value: number | null | undefined) => reportHoursDelta(value, props.language);
const delta = (value: number | null | undefined) => value == null ? translate(props.language, "Chưa có số để so sánh") : `${Math.round(value) > 0 ? "+" : ""}${Math.round(value)} ${props.language === "vi" ? "điểm %" : "ポイント"}`;
const date = (value: string | null | undefined) => value ? value.slice(0, 10) : "—";
</script>

<template>
  <div class="progress-scroll">
    <table class="progress-table">
      <thead><tr><th>{{ language === 'vi' ? 'Công đoạn' : '工程' }}</th><th>{{ language === 'vi' ? 'Trước → Hiện tại' : '前回 → 現在' }}</th><th>{{ language === 'vi' ? 'Chênh lệch' : '増減' }}</th><th>{{ language === 'vi' ? 'Ước tính / Đã dùng / Còn lại (giờ)' : '見積 / 実績 / 残工数（時間）' }}</th><th>{{ language === 'vi' ? 'Dự kiến' : '予定日' }}</th><th>{{ language === 'vi' ? 'Thực tế' : '実績日' }}</th><th>{{ language === 'vi' ? 'Dự kiến push' : 'プッシュ予定日' }}</th><th>{{ language === 'vi' ? 'Ngày push' : 'プッシュ日' }}</th></tr></thead>
      <tbody>
        <tr v-for="stage in ticket.stages" :key="stage.key">
          <td><strong>{{ translate(language, stage.name) }}</strong><small v-if="stage.remain_kind === 'budget'" class="budget">{{ language === 'vi' ? 'Remain: ngân sách còn lại' : 'Remain：残予算工数' }}</small></td><td>{{ pct(stage.previous_percent) }} → {{ pct(stage.percent) }}</td>
          <td :class="{ positive: stage.delta != null && stage.delta > 0 }">{{ delta(stage.delta) }}</td>
          <td>{{ val(stage.est) }} / {{ val(stage.spent) }} / {{ val(stage.remain) }}<small v-if="stage.spent != null || stage.previous_spent != null" class="spent-comparison">{{ translate(language, 'Spent trước → hiện tại') }}: {{ hours(stage.previous_spent) }} → {{ hours(stage.spent) }}<span v-if="stage.spent_delta != null"> ({{ spentDelta(stage.spent_delta) }})</span></small></td><td>{{ date(stage.expected_date) }}</td><td>{{ date(stage.actual_date) }}</td><td>{{ date(stage.expected_push_date) }}</td><td>{{ date(stage.push_date) }}</td>
        </tr>
        <tr v-if="showTotal"><td>{{ language === 'vi' ? 'Ticket' : 'チケット' }}</td><td>{{ pct(ticket.previous_percent) }} → {{ pct(ticket.percent) }}</td><td>{{ delta(ticket.delta) }}</td><td>{{ val(ticket.est) }} / {{ val(ticket.spent) }} / {{ val(ticket.remain) }}<small v-if="ticket.spent != null || ticket.previous_spent != null" class="spent-comparison">{{ translate(language, 'Spent trước → hiện tại') }}: {{ hours(ticket.previous_spent) }} → {{ hours(ticket.spent) }}<span v-if="ticket.spent_delta != null"> ({{ spentDelta(ticket.spent_delta) }})</span></small></td><td>{{ date(ticket.expected_date) }}</td><td>{{ date(ticket.actual_date) }}</td><td>{{ date(ticket.expected_push_date) }}</td><td>{{ date(ticket.push_date) }}</td></tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.budget{display:block;color:#7b8796;font-size:10px;font-weight:400;margin-top:4px}
.spent-comparison{display:block;margin-top:5px;color:#475569;font-size:11px;font-variant-numeric:tabular-nums}
.progress-scroll{overflow-x:auto}.progress-table{width:100%;border-collapse:collapse;font-size:13px;text-align:left;white-space:nowrap}.progress-table th{font-size:11px;font-weight:600;color:#657084;background:#f6f8fb}.progress-table td,.progress-table th{padding:10px 12px;border-bottom:1px solid #e9edf3}.positive{color:#197553;font-weight:600}
</style>

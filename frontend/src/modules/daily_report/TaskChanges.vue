<script setup lang="ts">
import type { TaskProgressChange } from "./api";
import { translate, type ReportLanguage } from "./i18n";
import { reportHours, reportHoursDelta, reportPercent } from "./metricFormat";
defineProps<{ changes?: TaskProgressChange[]; language: ReportLanguage }>();
const kindLabels = { changed: "Có cập nhật", added: "Thêm mới", missing: "Không còn trong nguồn" };
</script>

<template>
  <section v-if="changes?.length" class="task-changes" data-testid="task-progress-changes">
    <h3>{{ translate(language, 'Task con thay đổi Spent / %') }}</h3>
    <div class="changes-scroll"><table>
      <thead><tr><th>{{ translate(language, 'STT') }}</th><th>{{ translate(language, 'Công việc con') }}</th><th>{{ translate(language, 'Công đoạn') }}</th><th>% · {{ translate(language, 'Trước → Hiện tại') }}</th><th>{{ translate(language, 'Spent trước → hiện tại') }}</th><th>{{ translate(language, 'Chênh lệch Spent') }}</th><th>{{ translate(language, 'Trạng thái') }}</th></tr></thead>
      <tbody><tr v-for="(change, index) in changes" :key="`${change.task_key}:${change.stage_key}`" :data-task-key="change.task_key" :data-phase="change.stage">
        <td>{{ index + 1 }}</td><th scope="row" class="task-name">{{ change.task_name }}<small v-if="change.task_story && change.task_story !== change.task_name" class="task-story">{{ change.task_story }}</small></th><td>{{ translate(language, change.stage) }}</td>
        <td class="metric" :class="{ changed: change.percent_changed }" :data-changed="change.percent_changed">{{ reportPercent(change.previous_percent, language) }} → {{ reportPercent(change.percent, language) }}</td>
        <td class="metric" :class="{ changed: change.spent_changed }" :data-changed="change.spent_changed">{{ reportHours(change.previous_spent, language) }} → {{ reportHours(change.spent, language) }}</td>
        <td class="metric">{{ reportHoursDelta(change.spent_delta, language) }}</td><td><span class="change-kind">{{ translate(language, kindLabels[change.kind]) }}</span></td>
      </tr></tbody>
    </table></div>
  </section>
</template>

<style scoped>
.task-changes{margin:16px 0;border:1px solid #cbdcf5;border-radius:8px;background:#fff;overflow:hidden}.task-changes h3{margin:0;padding:12px 14px;font-size:13px;font-weight:650;color:#1d4ed8;background:#eff6ff}.changes-scroll{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left;font-size:12px}th,td{padding:10px 12px;border-bottom:1px solid #e9edf3;vertical-align:top}thead th{background:#f8fafc;font-size:11px;font-weight:600;color:#64748b}.task-name{min-width:160px;font-weight:550;white-space:normal}.metric{white-space:nowrap;font-variant-numeric:tabular-nums}.changed{background:#eff6ff;color:#1d4ed8;font-weight:600}.change-kind{font-size:11px;color:#475569}
.task-story{display:block;margin-top:4px;color:#64748b;font-size:10px;font-weight:400}
</style>

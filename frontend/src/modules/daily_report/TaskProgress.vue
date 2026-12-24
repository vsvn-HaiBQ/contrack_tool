<script setup lang="ts">
import type { Ticket } from "./api";
import { translate } from "./i18n";
import TicketProgress from "./TicketProgress.vue";
defineProps<{ tasks: NonNullable<Ticket["tasks"]>; language: "vi" | "jp" }>();
</script>

<template>
  <details v-if="tasks.length" class="task-list" data-testid="estimate-tasks">
    <summary>{{ translate(language, 'Công việc con') }} <span>{{ tasks.length }}</span></summary>
    <p class="task-help">{{ translate(language, 'Số liệu công việc con để đối chiếu; không cộng lại với dòng tổng ticket.') }}</p>
    <details v-for="task in tasks" :key="task.key" class="task-row">
      <summary><strong>{{ task.name }}</strong><span>{{ task.source }}</span></summary>
      <p v-if="task.story && task.story !== task.name">{{ task.story }}</p>
      <TicketProgress :ticket="task" :language="language" :show-total="false" />
      <p v-if="task.notes">{{ task.notes }}</p>
      <p v-if="task.notes_jp" lang="ja">{{ task.notes_jp }}</p>
    </details>
  </details>
</template>

<style scoped>
.task-list{margin:14px 0;border:1px solid #e4e9f0;border-radius:8px;padding:12px}.task-list>summary{font-weight:600;cursor:pointer}.task-list>summary span{font-size:12px;color:#6a7890;margin-left:8px}.task-help{font-size:12px;color:#728096}.task-row{margin-top:10px;padding:10px;border-top:1px solid #e9edf3}.task-row>summary{display:flex;gap:16px;justify-content:space-between;cursor:pointer;font-size:12px}.task-row>summary span{color:#7b8796;white-space:nowrap}.task-row p{white-space:pre-wrap;font-size:12px;margin:10px 0}
</style>

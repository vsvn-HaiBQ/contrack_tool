<script setup lang="ts">
import { translate, type ReportLanguage } from "./i18n";
type View = "tickets" | "members";
const props = defineProps<{ modelValue: View; language: ReportLanguage; idPrefix: string }>();
const emit = defineEmits<{ (event: "update:modelValue", value: View): void }>();
const tabs: { key: View; label: string }[] = [{ key: "tickets", label: "Tiến độ theo ticket" }, { key: "members", label: "Công việc theo member" }];
function navigate(event: KeyboardEvent, index: number) {
  const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
    : event.key === "ArrowRight" ? (index + 1) % tabs.length : event.key === "ArrowLeft" ? (index + tabs.length - 1) % tabs.length : -1;
  if (next < 0) return;
  event.preventDefault();
  emit("update:modelValue", tabs[next].key);
  (event.currentTarget as HTMLElement).parentElement?.querySelector<HTMLButtonElement>(`#${props.idPrefix}-tab-${tabs[next].key}`)?.focus();
}
</script>

<template>
  <div class="report-tabs" role="tablist" :aria-label="translate(language, 'Góc nhìn báo cáo')">
    <button v-for="(tab, index) in tabs" :id="`${idPrefix}-tab-${tab.key}`" :key="tab.key" type="button" role="tab"
      :aria-selected="modelValue === tab.key" :aria-controls="`${idPrefix}-panel-${tab.key}`" :tabindex="modelValue === tab.key ? 0 : -1"
      @click="emit('update:modelValue', tab.key)" @keydown="navigate($event, index)">{{ translate(language, tab.label) }}</button>
  </div>
</template>

<style scoped>
.report-tabs{display:flex;gap:4px;overflow-x:auto;margin:12px 0 16px;border-bottom:1px solid #dbe3ee}.report-tabs button{flex-shrink:0;margin:0;padding:10px 14px;border:0;border-bottom:3px solid transparent;border-radius:6px 6px 0 0;background:transparent;color:#64748b;font-family:inherit;font-size:12px;font-weight:600;line-height:1.5;cursor:pointer;white-space:nowrap}.report-tabs button[aria-selected=true]{color:#1d4ed8;border-bottom-color:#2563eb;background:#eff6ff}.report-tabs button:hover{background:#f1f5f9}.report-tabs button:focus-visible{outline:2px solid #93c5fd;outline-offset:-3px}
</style>

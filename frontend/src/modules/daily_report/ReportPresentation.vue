<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { Editorial, Presentation } from "./api";
import { reportGroups, reportGroupLabels, statusKind } from "./grouping";
import type { ReportLanguage } from "./i18n";
import { translate } from "./i18n";
import TicketProgress from "./TicketProgress.vue";
import TaskChanges from "./TaskChanges.vue";
import ReportTabs from "./ReportTabs.vue";
import MemberWorkView from "./MemberWorkView.vue";
import TicketLinks from "./TicketLinks.vue";
import "./report-colors.css";

const props = defineProps<{ report: Presentation; language: ReportLanguage }>();
const reportTab = ref<"tickets" | "members">("tickets");
watch(() => props.report.report_date, () => { reportTab.value = "tickets"; });
const legacyLabels: Record<string, [string, string]> = { detail: ["Cần báo cáo chi tiết", "詳細報告"], updated: ["Có cập nhật", "更新あり"], pending: ["Pending", "保留"], unchanged: ["Chưa thay đổi", "変更なし"], done: ["Đã hoàn thành", "完了"], new: ["Chưa bắt đầu", "未着手"] };
const currentGrouping = computed(() => "confirm" in props.report.groups);
const groupOrder = computed(() => currentGrouping.value ? reportGroups.filter(group => group in props.report.groups) : Object.keys(legacyLabels));
const groupLabel = (group: string) => currentGrouping.value ? translate(props.language, reportGroupLabels[group as keyof typeof reportGroupLabels]) : legacyLabels[group][props.language === "vi" ? 0 : 1];
const legacyTones: Record<string, string> = { detail: "confirm", updated: "active", unchanged: "new" };
const groupTone = (group: string) => legacyTones[group] || group;
const narrativeFields = ["summary_vi", "summary_jp", "impact_vi", "impact_jp", "next_vi", "next_jp", "question_vi", "question_jp"] as const;
const hasNarrative = (editorial?: Partial<Editorial>) => narrativeFields.some(field => editorial?.[field]?.trim());
</script>

<template>
  <div class="presentation-views">
  <ReportTabs v-model="reportTab" :language="language" id-prefix="published-report" />
  <div v-show="reportTab === 'tickets'" :key="report.report_date" id="published-report-panel-tickets" role="tabpanel" aria-labelledby="published-report-tab-tickets" class="report-groups">
    <section v-for="group in groupOrder" :key="group" class="present-group" :data-report-group="group">
      <details :open="(currentGrouping ? ['confirm', 'active', 'pending', 'new'] : ['detail', 'updated', 'pending']).includes(group)">
        <summary class="group-title dr-tone" :data-report-tone="groupTone(group)">{{ groupLabel(group) }} <span class="count">{{ report.groups[group].length }}</span></summary>
        <details v-for="ticket in report.groups[group]" :key="ticket.key" class="ticket" :data-ticket-key="ticket.key">
          <summary class="ticket-heading"><TicketLinks :aliases="ticket.aliases" :language="language" /><strong>{{ ticket.title }}</strong><span class="badge dr-tone" :data-report-tone="ticket.status ? statusKind(ticket.status) : 'neutral'">{{ ticket.status || '—' }}</span><span class="muted">{{ ticket.assignee }}</span></summary>
          <div class="ticket-body"><TicketProgress :ticket="ticket" :language="language" /><TaskChanges :changes="ticket.task_changes" :language="language" />
            <div v-if="ticket.editorial && hasNarrative(ticket.editorial)" class="narrative"><div v-for="(labels, field) in { summary: ['Tình hình', '状況'], impact: ['Ảnh hưởng', '影響'], next: ['Bước tiếp theo', '次のアクション'], question: ['Cần khách xác nhận', 'お客様への確認事項'] }" :key="field"><h3>{{ labels[language === 'vi' ? 0 : 1] }}</h3><p>{{ ticket.editorial[`${field}_${language}` as keyof Editorial] || (language === 'vi' ? 'Chưa có nội dung được duyệt' : '承認済みの翻訳なし') }}</p></div></div>
          </div>
        </details>
      </details>
    </section>
  </div>
  <div v-if="reportTab === 'members'" id="published-report-panel-members" role="tabpanel" aria-labelledby="published-report-tab-members"><MemberWorkView :items="report.member_work || []" :language="language" :report-date="report.report_date" :baseline-date="report.baseline_date" /></div>
  </div>
</template>

<style scoped>
.group-title{font-size:15px;font-weight:700;margin:24px 0 12px;padding:11px 14px;cursor:pointer;border:1px solid var(--dr-border);border-left:4px solid var(--dr-ink);border-radius:7px;background:var(--dr-bg);color:var(--dr-ink)}.group-title:focus-visible{outline:2px solid var(--dr-ink);outline-offset:2px}.count{display:inline-block;padding:2px 8px;background:#fff;border:1px solid var(--dr-border);border-radius:6px;margin-left:8px;font-size:12px;color:var(--dr-ink)}
.ticket{border:1px solid #dfe5ed;border-radius:10px;background:#fff;margin:10px 0;overflow:hidden}.ticket-heading{padding:20px;display:flex;align-items:center;gap:12px;flex-wrap:wrap;cursor:pointer;list-style:disclosure-closed}.ticket-heading strong{font-size:16px;flex:1;min-width:180px}.badge{border-radius:5px;border:1px solid var(--dr-border);background:var(--dr-bg);color:var(--dr-ink);padding:3px 8px;font-size:11px;font-weight:650}.muted{color:#728096;font-size:12px}
.ticket-body{padding:0 18px 18px;border-top:1px solid #e9edf3}.ticket-body>.progress-scroll{margin:12px -6px}.narrative{display:grid;grid-template-columns:1fr 1fr;gap:20px;padding:4px 12px 12px}.narrative h3{color:#6a7990;font-size:12px;font-weight:650;margin:12px 0 6px}.narrative p{white-space:pre-wrap;font-size:13px;margin:6px 0;line-height:1.6}
@media(max-width:850px){.narrative{grid-template-columns:1fr}}
</style>

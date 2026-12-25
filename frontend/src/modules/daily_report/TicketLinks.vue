<script setup lang="ts">
import { computed } from "vue";
import { sessionState } from "../../shared/session";
import { translate, type ReportLanguage } from "./i18n";
import { redmineTicketUrl } from "./ticketLinks";

const props = defineProps<{ aliases: string[]; language: ReportLanguage; side?: "JP" | "VN" }>();
const tr = (message: string) => translate(props.language, message);
const links = computed(() => props.aliases.filter(alias => !props.side || alias.startsWith(`${props.side}:`)).map(alias => ({
  alias,
  label: props.side ? `#${alias.split(":")[1]}` : alias,
  href: redmineTicketUrl(alias, sessionState.systemSettings)
})));
</script>

<template>
  <span class="ticket-links">
    <template v-for="(link, index) in links" :key="link.alias">
      <span v-if="index" class="separator"> / </span>
      <a v-if="link.href" :href="link.href" target="_blank" rel="noopener noreferrer" :aria-label="`${tr('Mở ticket trên Redmine')} ${link.alias}`" :title="`${tr('Mở ticket trên Redmine')} ${link.alias} · ${tr('Tab mới')}`" @click.stop @keydown.stop>{{ link.label }}<span class="external-icon" aria-hidden="true">↗</span></a>
      <span v-else class="unavailable" :title="`${tr('Chưa có địa chỉ Redmine hợp lệ')} ${link.alias.split(':')[0]}`">{{ link.label }}</span>
    </template>
    <template v-if="!links.length">—</template>
  </span>
</template>

<style scoped>
.ticket-links{font-size:11px;font-weight:600;line-height:1.65}.ticket-links a{display:inline-flex;align-items:baseline;gap:2px;color:#1d4ed8;text-decoration:underline;text-decoration-color:#93c5fd;text-underline-offset:3px;white-space:nowrap;border-radius:2px}.ticket-links a:hover{color:#1e40af;text-decoration-color:currentColor}.ticket-links a:focus-visible{outline:2px solid #60a5fa;outline-offset:3px}.external-icon{font-size:10px;line-height:1}.separator{font-weight:400;color:#94a3b8}.unavailable{color:#64748b;cursor:help}
</style>

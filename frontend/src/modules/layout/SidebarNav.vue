<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute } from "vue-router";
import type { User, Version } from "../../shared/types";
import { getMenuItem, type MenuGroup } from "./navigation";

const props = defineProps<{
  me: User;
  groups: MenuGroup[];
  nodeServerWarning?: string | null;
  nodeServerUpdate?: { currentVersion?: string | null; latestVersion: string; installing: boolean } | null;
  nodeServerDownload?: { latestVersion: string; downloading: boolean } | null;
  versions: Version[];
  pinnedVersionId: number | null;
}>();

const emit = defineEmits<{
  logout: [];
  installNodeUpdate: [];
  downloadNodeServer: [];
  pinVersion: [versionId: number];
}>();

const route = useRoute();
const navRef = ref<HTMLElement | null>(null);
const mobileTrigger = ref<HTMLButtonElement | null>(null);
const accountRef = ref<HTMLElement | null>(null);
const accountTrigger = ref<HTMLButtonElement | null>(null);
const mobileMenuOpen = ref(false);
const openGroup = ref<string | null>(null);
const accountOpen = ref(false);
const nodeNotification = computed(() => [
  props.nodeServerWarning,
  props.nodeServerDownload ? `Local server ${props.nodeServerDownload.latestVersion} available to download` : null,
  props.nodeServerUpdate ? `Local server update: ${props.nodeServerUpdate.currentVersion || "unknown"} → ${props.nodeServerUpdate.latestVersion}` : null
].filter(Boolean).join("\n"));

const activeItem = computed(() => getMenuItem(route.name));
const activeGroup = computed(() => props.groups.find((group) => group.items.some((item) => item.routeName === activeItem.value?.routeName)));
const activeLabel = computed(() =>
  activeItem.value?.label ??
  (route.name === "settings" ? "Settings" : "Workspace")
);

function closeNavigation(restoreFocus = false) {
  if (restoreFocus) {
    const trigger = openGroup.value
      ? navRef.value?.querySelector<HTMLButtonElement>(`#nav-trigger-${openGroup.value}`)
      : mobileTrigger.value;
    trigger?.focus();
    if (trigger !== document.activeElement) mobileTrigger.value?.focus();
  }
  openGroup.value = null;
  mobileMenuOpen.value = false;
}

function closeAccount(restoreFocus = false) {
  if (restoreFocus) accountTrigger.value?.focus();
  accountOpen.value = false;
}

function closeOnOutsidePointer(event: PointerEvent) {
  if (!(event.target instanceof Node)) return;
  if (!navRef.value?.contains(event.target)) closeNavigation();
  if (!accountRef.value?.contains(event.target)) closeAccount();
}

function focusLeft(event: FocusEvent) {
  return event.currentTarget instanceof HTMLElement &&
    !(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget));
}

function closeOnEscape(event: KeyboardEvent) {
  if (openGroup.value || mobileMenuOpen.value) {
    closeNavigation(true);
  } else if (accountOpen.value) {
    closeAccount(true);
  } else {
    return;
  }
  event.stopPropagation();
}

watch(() => route.fullPath, () => {
  closeNavigation();
  closeAccount();
});

watch(() => props.groups, (groups) => {
  if (openGroup.value && !groups.some((group) => group.id === openGroup.value)) {
    openGroup.value = null;
  }
});

onMounted(() => document.addEventListener("pointerdown", closeOnOutsidePointer));
onBeforeUnmount(() => document.removeEventListener("pointerdown", closeOnOutsidePointer));
</script>

<template>
  <header class="sticky top-0 z-20 border-b border-slate-200 bg-white shadow-sm" @keydown.esc="closeOnEscape">
    <div class="mx-auto flex min-h-16 w-full max-w-7xl items-center justify-between gap-2 px-4 sm:gap-4 sm:px-6 lg:px-8">
      <RouterLink :to="{ name: 'home' }" class="flex shrink-0 items-center gap-2 rounded-md text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-indigo-600">
        <span class="grid size-8 place-items-center rounded-lg bg-indigo-600 text-white shadow-sm sm:size-9" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" class="size-5">
            <path d="M5 6h14M5 12h8M5 18h6m4-1 2 2 4-5" />
          </svg>
        </span>
        <span class="text-base font-semibold tracking-tight sm:text-lg">ConTrack</span>
      </RouterLink>

      <div class="flex min-w-0 items-center justify-end gap-2 sm:gap-3">
        <div v-if="versions.length" class="flex min-w-0 items-center gap-2">
          <label for="workspace-version" class="sr-only text-xs font-medium text-slate-600 sm:not-sr-only">Version</label>
          <select
            id="workspace-version"
            class="min-w-0 max-w-24 truncate rounded-lg border border-slate-200 bg-white px-2 py-2 text-sm text-slate-900 focus-visible:outline-2 focus-visible:outline-indigo-600 sm:max-w-56"
            :value="pinnedVersionId ?? versions[0]?.id"
            @change="emit('pinVersion', Number(($event.target as HTMLSelectElement).value))"
          >
            <option v-for="version in versions" :key="version.id" :value="version.id">{{ version.name }}</option>
          </select>
        </div>
        <div ref="accountRef" class="relative shrink-0" @focusout="focusLeft($event) && closeAccount()">
          <button
            ref="accountTrigger"
            type="button"
            class="relative flex items-center gap-2 rounded-lg border border-slate-200 bg-white p-1.5 text-slate-800 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-indigo-600 sm:pr-2.5"
            :aria-label="`Account: ${me.username}`"
            :aria-expanded="accountOpen"
            aria-controls="workspace-account"
            @click="accountOpen = !accountOpen; closeNavigation()"
          >
            <span class="grid size-7 shrink-0 place-items-center rounded-md bg-indigo-50 text-xs font-bold text-indigo-700" aria-hidden="true">{{ me.username.slice(0, 1).toUpperCase() }}</span>
            <span class="hidden max-w-32 truncate text-sm font-medium sm:block">{{ me.username }}</span>
            <span v-if="nodeNotification" role="img" :aria-label="nodeNotification" :title="nodeNotification" class="absolute -right-0.5 -top-0.5 size-2.5 rounded-full bg-amber-500 ring-2 ring-white"></span>
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" class="size-4 text-slate-500" aria-hidden="true"><path d="m5 8 5 5 5-5" /></svg>
          </button>
          <div v-show="accountOpen" id="workspace-account" class="absolute right-0 top-full z-30 mt-2 w-72 max-w-[calc(100vw-2rem)] rounded-xl border border-slate-200 bg-white p-1.5 shadow-lg">
            <div class="mb-1 border-b border-slate-100 px-3 py-2">
              <p class="truncate text-sm font-semibold text-slate-900">{{ me.username }}</p>
              <p class="truncate text-xs text-slate-500">{{ me.role }}</p>
            </div>
            <div v-if="nodeNotification" class="mb-1 grid gap-2 border-b border-slate-100 px-2 py-2">
              <p v-if="nodeServerWarning" class="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900 [overflow-wrap:anywhere]">{{ nodeServerWarning }}</p>
              <div v-if="nodeServerDownload" class="flex items-center justify-between gap-2 rounded-md bg-amber-50 px-3 py-2 text-xs font-medium text-amber-900">
                <span>Local server {{ nodeServerDownload.latestVersion }}</span>
                <button type="button" class="rounded bg-amber-700 px-2 py-1 text-white hover:bg-amber-800 disabled:cursor-not-allowed disabled:opacity-60" :disabled="nodeServerDownload.downloading" @click="emit('downloadNodeServer')">
                  {{ nodeServerDownload.downloading ? "Preparing" : "Download" }}
                </button>
              </div>
              <div v-if="nodeServerUpdate" class="grid gap-2 rounded-md bg-sky-50 px-3 py-2 text-xs font-medium text-sky-900">
                <span>Node {{ nodeServerUpdate.currentVersion || "unknown" }} &rarr; {{ nodeServerUpdate.latestVersion }}</span>
                <button type="button" class="justify-self-start rounded bg-sky-700 px-2 py-1 text-white hover:bg-sky-800 disabled:cursor-not-allowed disabled:opacity-60" :disabled="nodeServerUpdate.installing" @click="emit('installNodeUpdate')">
                  {{ nodeServerUpdate.installing ? "Updating" : "Update" }}
                </button>
              </div>
            </div>
            <RouterLink :to="{ name: 'settings' }" class="block rounded-md px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-indigo-600" @click="closeAccount(true)">
              Settings
            </RouterLink>
            <button type="button" class="block w-full rounded-md px-3 py-2 text-left text-sm font-medium text-red-700 hover:bg-red-50 focus-visible:outline-2 focus-visible:outline-indigo-600" @click="closeAccount(true); emit('logout')">
              Logout
            </button>
          </div>
        </div>
      </div>
    </div>

    <div class="border-t border-slate-100 bg-slate-50">
      <nav ref="navRef" aria-label="Main navigation" class="relative mx-auto grid min-h-12 max-w-7xl grid-cols-[auto_minmax(0,1fr)] items-center gap-x-3 px-4 sm:px-6 lg:flex lg:px-8" @focusout="focusLeft($event) && closeNavigation()">
        <button
          ref="mobileTrigger"
          type="button"
          class="flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm font-semibold text-slate-700 hover:bg-white focus-visible:outline-2 focus-visible:outline-indigo-600 lg:hidden"
          :aria-expanded="mobileMenuOpen"
          aria-controls="workspace-navigation"
          @click="mobileMenuOpen = !mobileMenuOpen; openGroup = null; closeAccount()"
        >
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" class="size-4" aria-hidden="true">
            <path :d="mobileMenuOpen ? 'm6 6 12 12M18 6 6 18' : 'M4 6h16M4 12h16M4 18h16'" />
          </svg>
          Menu
        </button>

        <ul
          id="workspace-navigation"
          class="col-span-2 row-start-2 max-h-[55dvh] gap-3 overflow-y-auto py-3 lg:flex lg:max-h-none lg:items-center lg:gap-1 lg:overflow-visible lg:py-1"
          :class="mobileMenuOpen ? 'grid' : 'hidden'"
        >
          <li v-for="group in groups" :key="group.id" class="relative min-w-0">
            <RouterLink
              v-if="group.direct"
              :to="{ name: group.items[0].routeName }"
              class="flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-indigo-600"
              :class="activeGroup?.id === group.id ? 'bg-indigo-100 text-indigo-800' : 'text-slate-600 hover:bg-white hover:text-slate-900'"
              :aria-current="activeGroup?.id === group.id ? 'page' : undefined"
              @click="closeNavigation(); closeAccount()"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" class="size-4 shrink-0" aria-hidden="true"><path :d="group.icon" /></svg>
              {{ group.label }}
            </RouterLink>
            <template v-else>
              <div class="flex items-center gap-2 px-2 py-1 text-xs font-semibold tracking-wide text-slate-600 uppercase lg:hidden">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" class="size-4" aria-hidden="true"><path :d="group.icon" /></svg>
                {{ group.label }}
              </div>
              <button
                :id="`nav-trigger-${group.id}`"
                type="button"
                class="hidden items-center gap-2 rounded-lg px-3 py-2 text-sm font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-indigo-600 lg:flex"
                :class="activeGroup?.id === group.id || openGroup === group.id ? 'bg-indigo-100 text-indigo-800' : 'text-slate-600 hover:bg-white hover:text-slate-900'"
                :aria-expanded="openGroup === group.id"
                :aria-controls="`nav-panel-${group.id}`"
                @click="openGroup = openGroup === group.id ? null : group.id; closeAccount()"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" class="size-4 shrink-0" aria-hidden="true"><path :d="group.icon" /></svg>
                {{ group.label }}
                <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7" class="size-3.5 shrink-0 transition-transform" :class="{ 'rotate-180': openGroup === group.id }" aria-hidden="true"><path d="m5 8 5 5 5-5" /></svg>
              </button>
              <ul
                :id="`nav-panel-${group.id}`"
                :aria-label="group.label"
                class="space-y-0.5 rounded-xl border border-slate-200 bg-white p-1.5 lg:absolute lg:left-0 lg:top-full lg:mt-1 lg:w-56 lg:shadow-lg"
                :class="openGroup === group.id ? 'lg:block' : 'lg:hidden'"
              >
                <li v-for="item in group.items" :key="item.routeName">
                  <RouterLink :to="{ name: item.routeName }" custom v-slot="{ href, navigate }">
                    <a
                      :href="href"
                      :aria-current="route.name === item.routeName ? 'page' : undefined"
                      class="flex items-center gap-2.5 rounded-md px-3 py-2 text-sm focus-visible:outline-2 focus-visible:outline-indigo-600"
                      :class="route.name === item.routeName ? 'bg-indigo-50 font-semibold text-indigo-800' : 'font-medium text-slate-700 hover:bg-slate-100'"
                      @click="navigate($event); closeNavigation(true)"
                    >
                      <span class="size-1.5 shrink-0 rounded-full" :class="route.name === item.routeName ? 'bg-indigo-600' : 'bg-slate-300'" aria-hidden="true"></span>
                      {{ item.label }}
                    </a>
                  </RouterLink>
                </li>
              </ul>
            </template>
          </li>
          <li v-if="!groups.length" class="px-2 text-sm text-slate-600">No tools available. Check Settings or ask your administrator.</li>
        </ul>

        <p class="col-start-2 row-start-1 ml-auto min-w-0 truncate text-right text-xs font-medium text-slate-600" :title="activeLabel">
          <span v-if="activeGroup && !activeGroup.direct" class="hidden lg:inline">{{ activeGroup.label }} <span class="mx-1 text-slate-400" aria-hidden="true">/</span></span>
          <span class="text-slate-800">{{ activeLabel }}</span>
        </p>
      </nav>
    </div>

  </header>
</template>

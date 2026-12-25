import { createRouter, createWebHistory } from "vue-router";
import LoginPage from "./modules/auth/LoginPage.vue";
import AppShell from "./modules/layout/AppShell.vue";
import SettingsPage from "./modules/settings/SettingsPage.vue";
import SyncTicketPage from "./modules/tickets/SyncTicketPage.vue";
import TicketDetailPage from "./modules/tickets/TicketDetailPage.vue";
import LogtimePage from "./modules/logtime/LogtimePage.vue";
import PullRequestPage from "./modules/pull_requests/PullRequestPage.vue";
import GitEolPage from "./modules/git_eol/GitEolPage.vue";
import BuildSourcePage from "./modules/build_source/BuildSourcePage.vue";
import ConfluencePreviewPage from "./modules/confluence_preview/ConfluencePreviewPage.vue";
import DocumentTranslationPage from "./modules/document_translation/DocumentTranslationPage.vue";
import NotesPage from "./modules/notes/NotesPage.vue";
import AuditPage from "./modules/audit/AuditPage.vue";
import { hasRequiredRedmineKeys, sessionReady, sessionState } from "./shared/session";
import { localServerApi } from "./shared/localServer";
import { canEditDailyReport, getMenuItem, hasMenuPermission, homeRouteName } from "./modules/layout/navigation";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", name: "login", component: LoginPage },
    {
      path: "/",
      component: AppShell,
      children: [
        {
          path: "",
          name: "home",
          redirect: () => ({ name: homeRouteName(sessionState.me, hasRequiredRedmineKeys()) })
        },
        { path: "settings", name: "settings", component: SettingsPage },
        { path: "tickets/sync", name: "sync", component: SyncTicketPage },
        { path: "tickets/detail/:jpIssueId?", name: "detail", component: TicketDetailPage },
        { path: "logtime", name: "logtime", component: LogtimePage },
        { path: "pull-requests", name: "pull-requests", component: PullRequestPage },
        { path: "git-eol", name: "git-eol", component: GitEolPage, meta: { keepAlive: true } },
        { path: "build-source", name: "build-source", component: BuildSourcePage, meta: { keepAlive: true } },
        { path: "confluence-preview", name: "confluence-preview", component: ConfluencePreviewPage, meta: { keepAlive: true } },
        { path: "document-translation", name: "document-translation", component: DocumentTranslationPage, meta: { keepAlive: true } },
        { path: "notes", name: "notes", component: NotesPage },
        { path: "daily-report", name: "daily-report", component: () => import("./modules/daily_report/DailyReportPage.vue") },
        { path: "daily-report/published", name: "daily-report-published", component: () => import("./modules/daily_report/DailyReportViewer.vue") },
        { path: "audit", name: "audit", component: AuditPage },
        { path: "contrack-environments", name: "contrack-environments", component: () => import("./modules/contrack_environments/ConTrackEnvironmentsPage.vue") },
        { path: "contrack-environments/masked-dump", name: "contrack-masked-dump", component: () => import("./modules/contrack_environments/MaskedDumpPage.vue") },
      ]
    }
  ]
});

async function isNodeServerAvailable() {
  try {
    const health = await localServerApi.health();
    return Boolean(health.ok);
  } catch {
    return false;
  }
}

router.beforeEach(async (to) => {
  if (!sessionReady.value) {
    return true;
  }
  const user = sessionState.me;
  if (!user || sessionState.needsSetup) {
    return to.name === "login" || { name: "login" };
  }
  const hasRedmineKeys = hasRequiredRedmineKeys();
  if (to.name === "daily-report" && !canEditDailyReport(user)) {
    return { name: "daily-report-published" };
  }
  const item = getMenuItem(to.name);
  if (to.name === "login" || (item && !hasMenuPermission(user, item))) {
    return { name: homeRouteName(user, hasRedmineKeys) };
  }
  if (!hasRedmineKeys && to.name !== "settings" && !item?.worksWithoutRedmine) {
    return { name: "settings" };
  }
  if (item?.requiresNode && !(await isNodeServerAvailable())) {
    return { name: homeRouteName(user, hasRedmineKeys, false) };
  }
  return true;
});

export default router;

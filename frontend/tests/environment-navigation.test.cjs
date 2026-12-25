const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const { computed, reactive } = require("vue");
const vueRouter = require("vue-router");

function loadTypeScript(file, resolve) {
  const source = fs.readFileSync(path.join(__dirname, "../src", file), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 }
  });
  const module = { exports: {} };
  new Function("require", "module", "exports", outputText)(resolve, module, module.exports);
  return module.exports;
}

const navigation = loadTypeScript("modules/layout/navigation.ts");

function createTestRouter(user, { hasRedmineKeys = true, nodeOnline = false, ready = true } = {}) {
  const sessionReady = { value: ready };
  const mocks = {
    "vue-router": { ...vueRouter, createWebHistory: vueRouter.createMemoryHistory },
    "./shared/session": {
      hasRequiredRedmineKeys: () => hasRedmineKeys,
      sessionReady,
      sessionState: { me: user, needsSetup: false }
    },
    "./shared/localServer": { localServerApi: { health: async () => ({ ok: nodeOnline }) } },
    "./modules/layout/navigation": navigation
  };
  const { default: router } = loadTypeScript("router.ts", (id) => {
    if (id.endsWith(".vue")) return { default: { name: "TestPage" } };
    assert.ok(Object.hasOwn(mocks, id), `Unexpected import: ${id}`);
    return mocks[id];
  });
  return { router, sessionReady };
}

function groupRoutes(groups) {
  return groups.map((group) => [group.id, group.items.map((item) => item.routeName)]);
}

test("admin gets the environment tool even when local tools are offline", () => {
  const admin = { role: "admin", permissions: [] };
  const offline = groupRoutes(navigation.visibleMenuGroups(admin, true, false));
  assert.deepEqual(offline, [
    ["work", ["detail", "sync", "logtime", "notes", "audit"]],
    ["development", ["pull-requests"]],
    ["documents", ["confluence-preview"]],
    ["contrack-rebuild", ["contrack-environments"]],
    ["daily-report", ["daily-report"]]
  ]);
  const online = navigation.visibleMenuGroups(admin, true, true).flatMap((group) => group.items);
  assert.ok(online.some((item) => item.routeName === "build-source"));
});

test("custom roles get only non-empty groups and menu visibility reacts to permission changes", () => {
  const user = reactive({ role: "release-coordinator", permissions: ["contrack_environments", "build_source"] });
  const groups = computed(() => groupRoutes(navigation.visibleMenuGroups(user, true, false)));
  assert.deepEqual(groups.value, [["contrack-rebuild", ["contrack-environments"]], ["daily-report", ["daily-report"]]]);
  user.permissions.splice(0, 1, "ticket_detail");
  assert.deepEqual(groups.value, [["work", ["detail"]], ["daily-report", ["daily-report"]]]);
});

test("ConTrack Rebuild and Daily Report are direct menu entries with their existing permissions", () => {
  const user = { role: "pm", permissions: ["contrack_environments", "daily_report"] };
  const groups = navigation.visibleMenuGroups(user, false, false);
  assert.deepEqual(groups.map(group => [group.label, group.direct, group.items[0].permission]), [
    ["ConTrack Rebuild", true, "contrack_environments"],
    ["Daily Report", true, "daily_report"]
  ]);
  assert.deepEqual(groupRoutes(navigation.visibleMenuGroups({ role: "viewer", permissions: [] }, false, false)), [["daily-report", ["daily-report"]]]);
  assert.equal(navigation.getMenuItem("contrack-masked-dump").label, "ConTrack Rebuild");
});

test("without Redmine keys, only tools that work without them are shown or routable", async () => {
  const user = { role: "qa", permissions: ["ticket_detail", "confluence_preview"] };
  assert.deepEqual(groupRoutes(navigation.visibleMenuGroups(user, false, false)), [["documents", ["confluence-preview"]], ["daily-report", ["daily-report"]]]);
  const { router } = createTestRouter(user, { hasRedmineKeys: false });
  await router.push("/tickets/detail/42");
  assert.equal(router.currentRoute.value.name, "settings");
  await router.push("/confluence-preview");
  assert.equal(router.currentRoute.value.name, "confluence-preview");
});

test("after session bootstrap a denied deep link goes to the first granted tool", async () => {
  const { router, sessionReady } = createTestRouter(
    { role: "release-coordinator", permissions: ["contrack_environments"] }, { ready: false }
  );
  await router.push("/tickets/detail/42");
  sessionReady.value = true;
  await router.replace({ path: router.currentRoute.value.path, force: true });
  assert.equal(router.currentRoute.value.name, "contrack-environments");
  await router.push({ name: "home" });
  assert.equal(router.currentRoute.value.name, "contrack-environments");
});

test("a local-only role can view published reports while the local server is down", async () => {
  const { router } = createTestRouter({ role: "builder", permissions: ["build_source"] });
  await router.push({ name: "home" });
  assert.equal(router.currentRoute.value.name, "daily-report-published");
  await router.push("/build-source");
  assert.equal(router.currentRoute.value.name, "daily-report-published");
});

test("every role can open published reports while editing remains permission-based", async () => {
  for (const role of ["dev", "qa", "custom-viewer"]) {
    const user = { role, permissions: [] };
    assert.equal(navigation.canEditDailyReport(user), false);
    const { router } = createTestRouter(user, { hasRedmineKeys: false });
    await router.push("/daily-report");
    assert.equal(router.currentRoute.value.name, "daily-report-published");
    await router.push("/daily-report/published");
    assert.equal(router.currentRoute.value.name, "daily-report-published");
  }
  assert.equal(navigation.canEditDailyReport({ role: "admin", permissions: [] }), true);
  for (const role of ["pm", "pa"]) {
    assert.equal(navigation.canEditDailyReport({ role, permissions: [] }), true);
    const editor = createTestRouter({ role, permissions: [] }, { hasRedmineKeys: false });
    await editor.router.push("/daily-report");
    assert.equal(editor.router.currentRoute.value.name, "daily-report");
  }
  assert.equal(navigation.canEditDailyReport({ role: "coordinator", permissions: ["daily_report"] }), true);
  assert.equal(navigation.canEditDailyReport(null), false);
  const editor = createTestRouter({ role: "coordinator", permissions: ["daily_report"] }, { hasRedmineKeys: false });
  await editor.router.push("/daily-report");
  assert.equal(editor.router.currentRoute.value.name, "daily-report");
  const guest = createTestRouter(null);
  await guest.router.push("/daily-report/published");
  assert.equal(guest.router.currentRoute.value.name, "login");
});

test("masked dump deep links share ConTrack permission and work without Redmine keys", async () => {
  const allowed = createTestRouter({ role: "qa", permissions: ["contrack_environments"] }, { hasRedmineKeys: false });
  await allowed.router.push("/contrack-environments/masked-dump");
  assert.equal(allowed.router.currentRoute.value.name, "contrack-masked-dump");
  const denied = createTestRouter({ role: "qa", permissions: ["ticket_detail"] });
  await denied.router.push("/contrack-environments/masked-dump");
  assert.equal(denied.router.currentRoute.value.name, "detail");
});

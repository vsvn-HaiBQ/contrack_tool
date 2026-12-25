/* Optional read-only source fixture: DAILY_REPORT_TEST_WORKBOOK points to the supplied file.
   Run against a fresh daily_report_harness.py instance. No Box/Codex connections. */
const { chromium } = require("../../.tmp/daily-report-tools/node_modules/playwright");
const { expect } = require("../../.tmp/daily-report-tools/node_modules/@playwright/test");
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");

(async () => {
  const filename = process.env.DAILY_REPORT_TEST_WORKBOOK;
  if (!filename) throw new Error("Set DAILY_REPORT_TEST_WORKBOOK to the temporary user workbook");
  const original = fs.readFileSync(filename);
  const artifacts = path.resolve(__dirname, "../../.tmp/daily-report-e2e");
  fs.mkdirSync(artifacts, { recursive: true });
  const browser = await chromium.launch({ channel: process.env.DAILY_TEST_BROWSER || "chrome", headless: true });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
  const runtimeErrors = [];
  const forbiddenCalls = [];
  let trackingDaily = false;
  page.on("pageerror", e => runtimeErrors.push(e.message));
  page.on("request", r => { if (trackingDaily && /\/api\/box\/|\/daily-reports\/[^/]+\/(fetch|analyze)$/.test(r.url())) forbiddenCalls.push(r.url()); });
  const base = process.env.DAILY_TEST_URL || "http://127.0.0.1:8019";
  try {
    await page.goto(`${base}/login`);
    await page.locator('input:not([type="password"])').fill("daily-pm");
    await page.locator('input[type="password"]').fill("DailyReport-test-123!");
    await page.getByRole("button", { name: "Login", exact: true }).click();
    await page.waitForURL(url => !url.pathname.includes("login"));
    await page.getByRole("link", { name: "Daily Report", exact: true }).click();
    await expect(page.locator('input[type="file"]')).toBeEnabled();
    trackingDaily = true;
    const uploadResponse = page.waitForResponse(r => /\/daily-reports\/[^/]+\/upload$/.test(r.url()) && r.request().method() === "POST");
    await page.locator('input[type="file"]').setInputFiles(filename);
    const response = await uploadResponse;
    assert.equal(response.status(), 200);
    const data = await response.json();
    assert.equal(data.last_error, null);
    assert.equal(data.draft.tickets.length, 19);
    assert.equal(data.draft.tickets.reduce((n, t) => n + t.tasks.length, 0), 147);
    assert.equal(data.draft.source.sheet, "estimate");
    assert.deepEqual(data.draft.source.layouts, ["estimate"]);
    await expect(page.locator('input[type="file"]')).toBeEnabled();
    await expect(page.locator(".stats > div").first()).toContainText("19");
    await expect(page.locator(".stats > div")).toHaveCount(3);
    await expect(page.getByText("Cần xác minh", { exact: true })).toHaveCount(0);
    await expect(page.getByText("Kiểm tra nguồn & số liệu", { exact: true })).toHaveCount(0);
    const reportTable = page.getByTestId("ticket-report-table");
    await expect(reportTable.locator("tbody.ticket-record")).toHaveCount(19);
    await expect(reportTable.locator('.ticket-code a')).toHaveCount(0);
    await expect(reportTable.locator('.ticket-code .unavailable').first()).toHaveAttribute('title', /Chưa có địa chỉ Redmine hợp lệ/);
    assert.deepEqual(await reportTable.locator(".ticket-summary > .row-number").allTextContents(), Array.from({ length: 19 }, (_, i) => String(i + 1)));
    for (const column of ["STT", "VSJP", "VSVN", "Tiêu đề", "Phụ trách", "Trạng thái", "Nội dung báo cáo", "Chi tiết"]) {
      await expect(reportTable.getByRole("columnheader", { name: column, exact: true })).toBeVisible();
    }
    await expect(reportTable.getByRole("columnheader", { name: "Thay đổi", exact: true })).toHaveCount(0);
    await expect(reportTable.locator(".update-cell")).toHaveCount(0);
    await expect(reportTable.getByRole("columnheader", { name: /Dev \(%\)/ })).toHaveCount(1);
    await expect(reportTable.getByRole("columnheader", { name: /Test \(%\)/ })).toHaveCount(1);
    const openTickets = data.draft.tickets.filter(t => (t.status || "").trim().toLowerCase() === "open");
    assert.ok(openTickets.length > 0);
    for (const ticket of openTickets) {
      const row = reportTable.locator(`tbody.ticket-record[data-ticket-key="${ticket.key}"]`);
      await expect(row).toHaveAttribute("data-report-group", "new");
      await expect(row.locator(".status-label")).toHaveText(ticket.status);
      if (ticket.stages.find(s => s.name === "Dev")?.percent === 0) {
        await expect(row.locator('[data-phase="Dev"] .progress-values')).toHaveText("— → Chưa tiến hành");
      }
    }
    const openRow = reportTable.locator(`tbody.ticket-record[data-ticket-key="${openTickets[0].key}"]`);
    await expect(reportTable.locator('.report-group-row[data-report-group="new"] .group-toggle')).toContainText("Chưa tiến hành");
    await openRow.locator(".ticket-star").click();
    await expect(openRow).toHaveAttribute("data-report-group", "confirm");
    await openRow.locator(".ticket-star").click();
    await expect(openRow).toHaveAttribute("data-report-group", "new");
    console.log(`PASS ${openTickets.length} source Open tickets are Not started; priority toggle restores the group`);
    await page.getByLabel("Tìm ticket", { exact: true }).fill("8568");
    await expect(reportTable.locator("tbody.ticket-record")).toHaveCount(1);
    await expect(reportTable.locator(".ticket-summary > .row-number")).toHaveText("1");
    await page.getByLabel("Tìm ticket", { exact: true }).fill("no-matching-ticket-xyz");
    await expect(reportTable.locator(".no-matches")).toHaveText("Không có ticket phù hợp");
    await page.getByLabel("Tìm ticket", { exact: true }).fill("");
    await expect(reportTable.locator("tbody.ticket-record")).toHaveCount(19);
    await reportTable.screenshot({ path: path.join(artifacts, "supplied-estimate-table-vi.png") });
    const sourceIssue = data.draft.issues.find(issue => issue.source.includes("estimate!O122"));
    assert.ok(sourceIssue);
    assert.ok(JSON.stringify(sourceIssue.raw).includes('"AI"'));
    assert.deepEqual(data.draft.acknowledgements, {});
    await expect(page.locator(".warning")).toHaveCount(0);
    const pendingData = data.draft.tickets.find(t => t.aliases.includes("JP:8568"));
    const pending = reportTable.locator(`tbody.ticket-record[data-ticket-key="${pendingData.key}"]`);
    await expect(pending).toHaveAttribute("data-report-group", "pending");
    assert.equal(pendingData.status, "Pending");
    assert.equal(pendingData.stages.find(s => s.name === "Dev").remain, 40);
    assert.equal(pendingData.stages.find(s => s.name === "Test").percent, null);
    await expect(pending.locator('[data-phase="Test"] .progress-values')).toHaveText("— → —");
    await pending.locator(".ticket-toggle").click();
    await expect(pending.getByTestId("estimate-tasks").locator(":scope > summary")).toContainText("15");
    await pending.getByTestId("estimate-tasks").locator(":scope > summary").click();
    await expect(pending.locator(".task-row")).toHaveCount(15);
    await pending.locator(".task-row > summary").first().click();
    await expect(pending.locator(".task-row .progress-table").first()).toBeVisible();
    console.log("PASS supplied lowercase estimate sheet: 19 tickets / 147 tasks / separate rollups / blank Test progress");

    const datesData = data.draft.tickets.find(t => t.aliases.includes("JP:6835"));
    assert.ok(datesData.aliases.includes("JP:8076"));
    assert.ok(datesData.expected_push_date.startsWith("2027-01-06"));
    assert.equal(datesData.push_date, null);
    assert.equal(datesData.actual_date, null);
    assert.ok(data.draft.tickets.some(t => t.stages.some(s => s.remain_kind === "budget" && s.remain < 0)));
    console.log("PASS linked ticket codes, planned push date, missing actual date and negative budget preserved");

    await page.getByTestId("daily-language-toggle").click();
    await expect(reportTable.locator('.report-group-row[data-report-group="new"] .group-toggle')).toContainText("未着手");
    await expect(reportTable.getByRole("columnheader", { name: "更新状況", exact: true })).toHaveCount(0);
    for (const ticket of openTickets.filter(t => t.stages.some(s => s.name === "Dev" && s.percent === 0))) {
      await expect(reportTable.locator(`tbody.ticket-record[data-ticket-key="${ticket.key}"] [data-phase="Dev"] .progress-values`)).toHaveText("— → 未着手");
    }
    await expect(reportTable.getByRole("columnheader", { name: "No.", exact: true })).toBeVisible();
    await expect(reportTable.getByRole("columnheader", { name: "報告内容", exact: true })).toBeVisible();
    await expect(pending.getByTestId("estimate-tasks").locator(":scope > summary")).toContainText("詳細作業");
    await expect(page.getByText("元データ・数値の確認", { exact: true })).toHaveCount(0);
    await expect(page.locator(".warning")).toHaveCount(0);
    await expect(pending.locator(".ticket-star")).toHaveAccessibleName(/優先確認 JP:8568/);
    await pending.locator(".ticket-star").click();
    await expect(pending).toHaveAttribute("data-report-group", "confirm");
    await expect(pending.locator(".ticket-star")).toHaveAttribute("aria-pressed", "true");
    await expect(pending.locator(".ticket-star")).toHaveAccessibleName(/優先確認を解除/);
    await expect(reportTable.locator("tbody.ticket-record").first()).toHaveAttribute("data-ticket-key", pendingData.key);
    await expect(pending.locator(".ticket-summary > .row-number")).toHaveText("1");
    await pending.locator(".ticket-star").click();
    await expect(pending).toHaveAttribute("data-report-group", "pending");
    await expect(pending.locator(".status-label")).toHaveText("Pending");
    await pending.locator(".ticket-star").click();
    await expect(reportTable.locator("tbody.ticket-record")).toHaveCount(19);
    assert.deepEqual(await reportTable.locator(".ticket-summary > .row-number").allTextContents(), Array.from({ length: 19 }, (_, i) => String(i + 1)));
    await pending.locator(".editor-grid > div").first().getByLabel("Tình hình", { exact: true }).fill("Chờ quyết định phần bổ sung 40h");
    await pending.locator(".editor-grid > div").nth(1).getByLabel("状況", { exact: true }).fill("追加40時間の実施判断待ち");
    // Also approve a priority ticket without entering any narrative.
    await openRow.locator(".ticket-star").click();
    await expect(openRow).toHaveAttribute("data-report-group", "confirm");
    await expect(openRow.locator(".ticket-body")).toHaveCount(0);
    const blockedPublish = page.waitForResponse(r => /\/daily-reports\/[^/]+\/publish$/.test(r.url()) && r.request().method() === "POST");
    await page.getByRole("button", { name: "報告を確定", exact: true }).click();
    assert.equal((await blockedPublish).status(), 400);
    await expect(page.getByRole("alert").filter({ hasText: "優先チケットがPM未承認です" })).toContainText(openTickets[0].aliases[0]);
    const bulkSaved = page.waitForResponse(r => /\/daily-reports\/[^/]+\/draft$/.test(r.url()) && r.request().method() === "PUT");
    await page.getByRole("button", { name: "すべて承認", exact: true }).click();
    const bulkData = await (await bulkSaved).json();
    assert.equal(bulkData.draft.tickets.length, 19);
    assert.ok(bulkData.draft.tickets.every(ticket => bulkData.draft.editorials[ticket.key].approved));
    assert.equal(bulkData.draft.editorials[openTickets[0].key].summary_vi, "");
    assert.equal(bulkData.draft.editorials[openTickets[0].key].summary_jp, "");
    await expect(pending.getByLabel("お客様向け内容をPMが承認")).toBeChecked();
    await pending.locator(".ticket-toggle").click();
    await expect(pending.locator(".summary-preview")).toHaveText("追加40時間の実施判断待ち");
    await expect(pending.locator(".review-label")).toHaveText("承認済み");
    await reportTable.screenshot({ path: path.join(artifacts, "supplied-estimate-table-jp.png") });
    await pending.locator(".ticket-toggle").click();
    const publishedResponse = page.waitForResponse(r => /\/daily-reports\/[^/]+\/publish$/.test(r.url()) && r.request().method() === "POST");
    await page.getByRole("button", { name: "報告を確定", exact: true }).click();
    assert.equal((await publishedResponse).status(), 200);
    await page.getByRole("button", { name: "プレゼンテーション ↗", exact: true }).click();
    const presentation = page.getByTestId("daily-presentation");
    await expect(presentation).toBeVisible();
    assert.deepEqual(await presentation.locator(".present-group").evaluateAll(items => items.map(item => item.dataset.reportGroup)), ["confirm", "active", "pending", "new", "done"]);
    await expect(presentation.locator('.present-group[data-report-group="new"] .group-title')).toContainText("未着手");
    for (const ticket of openTickets.slice(1)) {
      await expect(presentation.locator(`.present-group[data-report-group="new"] details.ticket[data-ticket-key="${ticket.key}"]`)).toHaveCount(1);
    }
    const withoutSummary = presentation.locator(`.present-group[data-report-group="confirm"] details.ticket[data-ticket-key="${openTickets[0].key}"]`);
    await expect(withoutSummary).not.toHaveAttribute('open');
    await withoutSummary.locator(':scope > summary').click();
    await expect(withoutSummary.locator('.progress-table')).toBeVisible();
    await expect(withoutSummary.locator('.narrative')).toHaveCount(0);
    console.log("PASS priority ticket without narrative finalizes after bulk approval; unapproved tickets remain blocked with translated codes");
    await expect(presentation.locator(".group-title").first()).toContainText("優先確認");
    await expect(presentation.locator(`details.ticket[data-ticket-key="${pendingData.key}"]`)).toHaveCount(1);
    const presentedPending = presentation.locator(`details.ticket[data-ticket-key="${pendingData.key}"]`);
    await expect(presentedPending).not.toHaveAttribute('open');
    await presentedPending.locator(':scope > summary').click();
    await expect(presentation.getByText("追加40時間の実施判断待ち", { exact: true })).toBeVisible();
    await expect(presentation.locator(".warning, .task-list, pre")).toHaveCount(0);
    await page.screenshot({ path: path.join(artifacts, "supplied-estimate-jp.png"), fullPage: true });
    await page.getByTestId("daily-language-toggle").click();
    await expect(presentation.getByText("Chờ quyết định phần bổ sung 40h", { exact: true })).toBeVisible();
    assert.deepEqual(forbiddenCalls, []);
    assert.deepEqual(runtimeErrors, []);
    assert.deepEqual(fs.readFileSync(filename), original);
    console.log("PASS source check section removed in VI/JP; finalize with unacknowledged source diagnostics; PM approval retained; no Box/Codex calls; original file unchanged");
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, "supplied-estimate-failure.png"), fullPage: true });
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

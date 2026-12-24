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
    await page.getByRole("button", { name: "Work", exact: true }).click();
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
    await expect(page.locator(".warning")).toHaveCount(1);
    await expect(page.locator(".warning .muted")).toContainText("estimate!O122");
    await expect(page.locator(".warning pre")).toContainText('"AI"');
    const pendingData = data.draft.tickets.find(t => t.aliases.includes("JP:8568"));
    const pending = page.locator(`details.ticket[data-ticket-key="${pendingData.key}"]`);
    assert.equal(pendingData.status, "Pending");
    assert.equal(pendingData.stages.find(s => s.name === "Dev").remain, 40);
    assert.equal(pendingData.stages.find(s => s.name === "Test").percent, null);
    await pending.locator(":scope > summary").click();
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
    await expect(pending.getByTestId("estimate-tasks").locator(":scope > summary")).toContainText("詳細作業");
    await expect(page.locator(".warning strong")).toContainText("値を読み取れません");
    await page.locator(".warning input").fill("テスト用データ確認：O122の文字列AIを確認。元ファイルは変更しない。");
    await pending.getByLabel("詳細報告の先頭に固定").check();
    await pending.locator(".editor-grid > div").first().getByLabel("Tình hình", { exact: true }).fill("Chờ quyết định phần bổ sung 40h");
    await pending.locator(".editor-grid > div").nth(1).getByLabel("状況", { exact: true }).fill("追加40時間の実施判断待ち");
    await pending.getByLabel("お客様向け内容をPMが承認").check();
    const publishedResponse = page.waitForResponse(r => /\/daily-reports\/[^/]+\/publish$/.test(r.url()) && r.request().method() === "POST");
    await page.getByRole("button", { name: "報告を確定", exact: true }).click();
    assert.equal((await publishedResponse).status(), 200);
    await page.getByRole("button", { name: "プレゼンテーション ↗", exact: true }).click();
    const presentation = page.getByTestId("daily-presentation");
    await expect(presentation).toBeVisible();
    await expect(presentation.locator(`details.ticket[data-ticket-key="${pendingData.key}"]`)).toHaveCount(1);
    await expect(presentation.getByText("追加40時間の実施判断待ち", { exact: true })).toBeVisible();
    await expect(presentation.locator(".warning, .task-list, pre")).toHaveCount(0);
    await page.screenshot({ path: path.join(artifacts, "supplied-estimate-jp.png"), fullPage: true });
    await page.getByTestId("daily-language-toggle").click();
    await expect(presentation.getByText("Chờ quyết định phần bổ sung 40h", { exact: true })).toBeVisible();
    assert.deepEqual(forbiddenCalls, []);
    assert.deepEqual(runtimeErrors, []);
    assert.deepEqual(fs.readFileSync(filename), original);
    console.log("PASS source warning review, PM approval, VI/JP finalization; no Box/Codex calls; original file unchanged");
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, "supplied-estimate-failure.png"), fullPage: true });
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

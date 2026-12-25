/* Run against a fresh daily_report_harness.py and the real frontend build.
   Report imports, day markers, approvals and finalization all use the normal UI. */
const { chromium } = require("../../.tmp/daily-report-tools/node_modules/playwright");
const { expect } = require("../../.tmp/daily-report-tools/node_modules/@playwright/test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const artifacts = path.join(root, ".tmp/daily-report-e2e");
fs.mkdirSync(artifacts, { recursive: true });
execFileSync(path.join(root, ".venv/Scripts/python.exe"), ["-c", `from pathlib import Path
from app.modules.daily_report.sample import sample_bytes
for value in [68,74,76,84,90]:
    Path(f'.tmp/daily-report-e2e/weekly-{value}.xlsx').write_bytes(sample_bytes(value/100))`],
{ cwd: root, env: { ...process.env, PYTHONPATH: path.join(root, "backend") } });

(async () => {
  const base = process.env.DAILY_TEST_URL || "http://127.0.0.1:8019";
  const password = "DailyReport-test-123!";
  const browser = await chromium.launch({ channel: process.env.DAILY_TEST_BROWSER || "chrome", headless: true });
  const context = await browser.newContext({ viewport: { width: 1600, height: 1100 } });
  const page = await context.newPage();
  const errors = [];
  const providerCalls = [];
  let trackingReport = false;
  page.on("pageerror", error => errors.push(error.message));
  page.on("request", request => { if (trackingReport && /\/api\/box\/(?!status(?:\?|$))|\/daily-reports\/[^/]+\/(fetch|analyze)$/.test(request.url())) providerCalls.push(request.url()); });
  const response = (day, suffix = "", method = "GET") => page.waitForResponse(r => r.url().endsWith(`/api/daily-reports/${day}${suffix}`) && r.request().method() === method && r.status() === 200);
  const loaded = () => expect(page.getByLabel("Báo cáo tuần", { exact: true })).toBeEnabled();
  const setDay = async day => {
    if (await page.getByLabel("Ngày báo cáo", { exact: true }).inputValue() === day) { await loaded(); return; }
    const read = response(day);
    await page.getByLabel("Ngày báo cáo", { exact: true }).fill(day);
    await page.getByLabel("Ngày báo cáo", { exact: true }).press("Tab");
    await read;
    await loaded();
  };
  const mark = async (day, checked = true) => {
    const saved = page.waitForResponse(r => r.url().endsWith(`/api/daily-reports/${day}/draft`) && r.request().method() === 'PUT' && r.status() === 200 && r.request().postDataJSON().is_weekly === checked);
    await page.getByLabel("Báo cáo tuần", { exact: true }).setChecked(checked);
    const result = await (await saved).json();
    await loaded();
    assert.equal(result.draft.is_weekly, checked);
    if (checked) await expect(page.getByLabel("Báo cáo tuần", { exact: true })).toBeChecked();
    else await expect(page.getByLabel("Báo cáo tuần", { exact: true })).not.toBeChecked();
    return result;
  };
  const upload = async (day, percent) => {
    const imported = response(day, "/upload", "POST");
    await page.locator('input[type="file"]').setInputFiles(path.join(artifacts, `weekly-${percent}.xlsx`));
    const data = await (await imported).json();
    await loaded();
    return data;
  };
  const approve = async day => {
    const saved = response(day, "/draft", "PUT");
    await page.getByRole("button", { name: "Duyệt toàn bộ", exact: true }).click();
    await saved;
    await loaded();
  };
  const publish = async day => {
    const finalized = response(day, "/publish", "POST");
    await page.getByRole("button", { name: "Chốt báo cáo", exact: true }).click();
    const data = await (await finalized).json();
    await expect(page.getByRole("button", { name: "Trình bày ↗", exact: true })).toBeEnabled();
    return data;
  };
  const login = async (tab, username) => {
    await tab.goto(`${base}/login`);
    await tab.locator('input:not([type="password"])').fill(username);
    await tab.locator('input[type="password"]').fill(password);
    await tab.getByRole("button", { name: "Login", exact: true }).click();
    await tab.waitForURL(url => !url.pathname.includes("login"));
    await tab.getByRole("link", { name: "Daily Report", exact: true }).click();
  };
  const pending = page.locator('tbody.ticket-record').filter({ hasText: '#8568' });
  try {
    // Create an actual PM in the isolated harness; report work below uses the UI.
    const setup = await browser.newContext();
    assert.equal((await setup.request.post(`${base}/api/auth/login`, { data: { username: "daily-pm", password } })).status(), 200);
    assert.equal((await setup.request.post(`${base}/api/users`, { data: { username: "weekly-pm", password, role: "pm" } })).status(), 200);
    await setup.close();
    await login(page, "weekly-pm");
    await loaded();
    trackingReport = true;
    await setDay("2026-12-18");
    await upload("2026-12-18", 68);
    await approve("2026-12-18");
    const frozen = await publish("2026-12-18");
    await mark("2026-12-18");
    assert.deepEqual(await (await page.request.get(`${base}/api/daily-reports/2026-12-18/presentation`)).json(), frozen);
    console.log("PASS actual PM can mark a finalized day as a weekly checkpoint without changing its frozen presentation");

    await setDay("2026-12-24");
    await expect(page.getByLabel("Báo cáo tuần", { exact: true })).not.toBeChecked();
    await upload("2026-12-24", 74);
    await expect(pending.locator('[data-phase="Dev"] .progress-values')).toHaveText("68% → 74%");
    const columns = await page.getByTestId('ticket-report-table').locator('thead th').allTextContents();
    await approve("2026-12-24");
    await publish("2026-12-24");

    await setDay("2026-12-25");
    await upload("2026-12-25", 76);
    await expect(pending.locator('[data-phase="Dev"] .progress-values')).toHaveText("74% → 76%");
    await pending.locator('.ticket-star').click();
    await approve("2026-12-25");
    await pending.locator('.ticket-toggle').click();
    await pending.getByLabel('Ghi chú riêng của PM', { exact: true }).fill('WEEKLY PRIVATE NOTE');
    await pending.locator('.ticket-toggle').click();
    await mark("2026-12-25");
    await expect(pending.locator('.review-label')).toHaveText("Chưa duyệt");
    await expect(pending.locator('.ticket-toggle')).toHaveAttribute('aria-expanded', 'false');
    await expect(pending.locator('.report-comparison')).toContainText("2026-12-18 → 2026-12-25");
    await expect(pending.locator('[data-phase="Dev"] .progress-values')).toHaveText("68% → 76%");
    assert.deepEqual(await page.getByTestId('ticket-report-table').locator('thead th').allTextContents(), columns);
    await page.reload();
    await loaded();
    // Reload opens today's report; return to the persisted weekly day.
    await setDay("2026-12-25");
    await expect(page.getByLabel("Báo cáo tuần", { exact: true })).toBeChecked();
    await upload("2026-12-25", 76);
    await expect(page.getByLabel("Báo cáo tuần", { exact: true })).toBeChecked();
    await expect(pending.locator('[data-phase="Dev"] .progress-values')).toHaveText("68% → 76%");
    await mark("2026-12-25", false);
    await expect(pending.locator('[data-phase="Dev"] .progress-values')).toHaveText("74% → 76%");
    await mark("2026-12-25");
    await approve("2026-12-25");
    const weekly = await publish("2026-12-25");
    assert.equal(weekly.baseline_date, "2026-12-18");
    assert.equal(weekly.is_weekly, true);
    assert.ok(!JSON.stringify(weekly).includes('WEEKLY PRIVATE NOTE'));
    await page.getByRole('button', { name: 'Trình bày ↗', exact: true }).click();
    const presentation = page.getByTestId('daily-presentation');
    await expect(presentation.locator('.report-period')).toHaveText('Báo cáo tuần');
    await expect(presentation.locator('.present-head')).toContainText('2026-12-18');
    const card = presentation.locator('details.ticket').filter({ hasText: 'JP:8568' });
    await card.locator(':scope > summary').click();
    await expect(card.getByText('68% → 76%', { exact: true })).toBeVisible();
    await page.screenshot({ path: path.join(artifacts, 'weekly-presentation.png'), fullPage: true });
    await page.getByRole('button', { name: 'Về chuẩn bị', exact: true }).click();
    console.log("PASS weekly mode persists across reload/import; toggles recalculate without Excel refetch; same report format, weekly 68→76 instead of daily 74→76");

    await setDay("2026-12-31");
    await upload("2026-12-31", 84);
    await approve("2026-12-31");
    await publish("2026-12-31");
    await setDay("2027-01-01");
    await mark("2027-01-01");
    await upload("2027-01-01", 90);
    await expect(pending.locator('.report-comparison')).toContainText('2026-12-25 → 2027-01-01');
    await expect(pending.locator('[data-phase="Dev"] .progress-values')).toHaveText('76% → 90%');
    await page.getByTestId('daily-language-toggle').click();
    await expect(page.getByLabel('週次報告', { exact: true })).toBeChecked();
    await expect(page.locator('.source-line')).toContainText('前回の週次報告： 2026-12-25');
    console.log("PASS next weekly report uses the newest weekly checkpoint; intervening daily reports are skipped; VI/JP labels work");

    const readerContext = await browser.newContext();
    const reader = await readerContext.newPage();
    const readerWrites = [];
    reader.on('pageerror', error => errors.push(error.message));
    reader.on('request', request => { if (request.url().includes('/daily-reports/') && request.method() !== 'GET') readerWrites.push(request.url()); });
    await login(reader, 'daily-member');
    await reader.getByLabel('Báo cáo đã chốt', { exact: true }).selectOption({ label: '2026-12-25 · weekly-pm · Báo cáo tuần' });
    await expect(reader.locator('.report-meta')).toContainText('2026-12-18');
    await expect(reader.locator('.report-meta h2')).toContainText('Báo cáo tuần');
    const readerCard = reader.locator('details.ticket').filter({ hasText: 'JP:8568' });
    await readerCard.locator(':scope > summary').click();
    await expect(readerCard.getByText('68% → 76%', { exact: true })).toBeVisible();
    await expect(reader.locator('input, textarea')).toHaveCount(0);
    assert.deepEqual(readerWrites, []);
    await readerContext.close();
    assert.deepEqual(errors, []);
    assert.deepEqual(providerCalls, []);
    console.log("PASS readonly member sees finalized weekly comparison without write controls; no Box/Codex calls or browser errors");
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, 'weekly-failure.png'), fullPage: true });
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

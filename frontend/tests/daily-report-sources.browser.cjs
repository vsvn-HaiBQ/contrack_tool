/* Fresh daily_report_harness.py + real frontend build. Invented workbooks only;
   no Box/Codex calls and no modifications to user-provided workbooks. */
const { chromium } = require('../../.tmp/daily-report-tools/node_modules/playwright');
const { expect } = require('../../.tmp/daily-report-tools/node_modules/@playwright/test');
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');
const artifacts = path.join(root, '.tmp/daily-report-e2e');
fs.mkdirSync(artifacts, { recursive: true });
execFileSync(path.join(root, '.venv/Scripts/python.exe'), ['-c', `from pathlib import Path
from test_daily_report_sources import multisheet_bytes
for name,spent,pct in [('before',4,.25),('after',6,.35),('later',99,.9)]:
    Path(f'.tmp/daily-report-e2e/sources-{name}.xlsx').write_bytes(multisheet_bytes(checklist_spent=spent,execute_percent=pct))`],
{ cwd: root, env: { ...process.env, PYTHONPATH: [path.join(root, 'backend'), path.join(root, 'backend/tests')].join(path.delimiter) } });

(async () => {
  const base = process.env.DAILY_TEST_URL || 'http://127.0.0.1:8019';
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
  const errors = [], providers = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => { if (/\/daily-reports\/[^/]+\/(fetch|analyze)$/.test(request.url())) providers.push(request.url()); });
  const response = (day, suffix, method = 'POST') => page.waitForResponse(r => r.url().endsWith(`/api/daily-reports/${day}${suffix}`) && r.request().method() === method && r.status() === 200);
  const ready = () => expect(page.locator('input[type="file"]')).toBeEnabled();
  const setDay = async day => {
    const loaded = response(day, '', 'GET');
    await page.getByLabel('Ngày báo cáo', { exact: true }).fill(day);
    await page.getByLabel('Ngày báo cáo', { exact: true }).press('Tab');
    await loaded; await ready();
  };
  const upload = async (day, fixture) => {
    const imported = response(day, '/upload');
    await page.locator('input[type="file"]').setInputFiles(path.join(artifacts, `sources-${fixture}.xlsx`));
    const data = await (await imported).json(); await ready(); return data;
  };
  const publish = async day => {
    const done = response(day, '/publish');
    await page.getByRole('button', { name: 'Chốt báo cáo', exact: true }).click();
    const frozen = await (await done).json(); await ready(); return frozen;
  };
  try {
    await page.goto(`${base}/login`);
    await page.locator('input:not([type="password"])').fill('daily-pm');
    await page.locator('input[type="password"]').fill('DailyReport-test-123!');
    await page.getByRole('button', { name: 'Login', exact: true }).click();
    await page.waitForURL(url => !url.pathname.includes('login'));
    await page.getByRole('link', { name: 'Daily Report', exact: true }).click(); await ready();
    await page.getByRole('button', { name: 'Cấu hình nguồn', exact: true }).click();
    await expect(page.getByLabel('Thêm ticket từ Defect / Defects', { exact: true })).toBeChecked();
    await expect(page.getByLabel('Ghép tiến độ từ Est_Test', { exact: true })).toBeChecked();
    await page.getByRole('button', { name: 'Cấu hình nguồn', exact: true }).click();
    await setDay('2026-12-24');
    const before = await upload('2026-12-24', 'before');
    assert.deepEqual(before.draft.source.sheets, ['Estimate', 'Defects', 'Est_Test']);
    assert.equal(before.draft.tickets.length, 4);
    await expect(page.locator('.source-line')).toContainText('Estimate / Defects / Est_Test');
    const table = page.getByTestId('ticket-report-table');
    await expect(table.locator('tbody.ticket-record')).toHaveCount(4);
    const key = before.draft.tickets.find(ticket => ticket.aliases.includes('JP:8001')).key;
    const ticket = table.locator(`tbody.ticket-record[data-ticket-key="${key}"]`);
    await expect(ticket.locator('.ticket-summary [data-phase="Checklist"]')).toContainText('50%');
    await expect(ticket.locator('.ticket-summary [data-phase="Run test"]')).toContainText('25%');
    await publish('2026-12-24');
    await setDay('2026-12-25');
    const after = await upload('2026-12-25', 'after');
    assert.equal(after.draft.baseline_date, '2026-12-24');
    await expect(ticket.locator('.ticket-summary [data-phase="Run test"]')).toContainText('25% → 35%');
    await expect(ticket.locator('.comparison-phase').filter({ hasText: 'Checklist' })).toContainText('4h → 6h');
    await ticket.locator('.ticket-toggle').click();
    const tasks = ticket.getByTestId('estimate-tasks');
    await tasks.locator(':scope > summary').click();
    const testTask = tasks.locator('.task-row').filter({ has: page.locator('summary strong', { hasText: 'Est_Test' }) });
    await testTask.locator(':scope > summary').click();
    await expect(testTask).toContainText('Est_Test!4');
    await expect(testTask).toContainText('25% → 35%');
    console.log('PASS Estimate + Defects add four source tickets; Checklist/Execute attach to the same ticket and retain previous/current percent and Spent');

    await page.getByRole('tab', { name: 'Công việc theo member', exact: true }).click();
    const board = page.getByTestId('member-work-view');
    const shared = board.locator('tbody.member-group[data-member="TesterA"]');
    await expect(shared.locator('.member-name')).toHaveCount(1);
    await expect(shared.locator('.member-summary')).toHaveCount(2);
    await expect(board.locator('tbody.member-group[data-member="TesterB"]')).toHaveCount(1);
    const current = board.locator('tbody.member-group[data-member="TesterC"]');
    await expect(current.locator('.member-summary')).toHaveAttribute('data-work-status', 'in_progress');
    await expect(board.locator('tbody.member-group[data-member="OldTester"]')).toHaveCount(0);
    await expect(board.locator('tbody.member-group[data-member="DeveloperFallback"]')).toHaveCount(1);
    await current.locator('.member-toggle').click();
    await expect(current.locator('.member-task-table')).toContainText('25% → 35%');
    await expect(current.locator('.member-task-table')).not.toContainText('Checklist');
    await page.screenshot({ path: path.join(artifacts, 'sources-members.png'), fullPage: true });
    const frozen = await publish('2026-12-25');
    await page.getByRole('button', { name: 'Trình bày ↗', exact: true }).click();
    await page.getByRole('tab', { name: 'Công việc theo member', exact: true }).click();
    await expect(board.locator('tbody.member-group[data-member="TesterC"]')).toHaveCount(1);
    await page.getByTestId('daily-language-toggle').click();
    await expect(page.getByRole('tab', { name: '担当者別の作業', exact: true })).toHaveAttribute('aria-selected', 'true');
    await page.getByRole('tab', { name: 'チケット別進捗', exact: true }).click();
    await expect(page.locator('.presentation')).toContainText('35%');
    await page.screenshot({ path: path.join(artifacts, 'sources-presentation-jp.png'), fullPage: true });
    await page.getByRole('button', { name: '準備に戻る', exact: true }).click();
    await page.getByTestId('daily-language-toggle').click();
    await upload('2026-12-25', 'later');
    assert.deepEqual(await (await page.request.get(`${base}/api/daily-reports/2026-12-25/presentation`)).json(), frozen);
    assert.deepEqual(errors, []); assert.deepEqual(providers, []);
    console.log('PASS tester assignments, shared owners, handover and parent-only developer work; VI/JP member/presentation; finalized test metrics stay frozen after reimport');
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, 'sources-failure.png'), fullPage: true });
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

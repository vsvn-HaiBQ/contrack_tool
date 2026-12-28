/* Fresh daily_report_harness.py required. All report changes use the real UI;
   fixture numbers are invented and never modify the user's Excel workbook. */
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
from io import BytesIO
from openpyxl import load_workbook
from test_daily_report_estimate import estimate_bytes
for name,pct,spent,childpct,childspent,other in [('before',.68,14,.68,7,7),('middle',.73,20,.72,8,7),('after',.764,22,.794,10.25,9),('later',.99,99,.99,38,10)]:
    wb=load_workbook(BytesIO(estimate_bytes()))
    ws=wb.active
    for cell,value in {'J4':pct,'M4':spent,'J5':childpct,'M5':childspent,'M6':other,'O8':None,'W5':'PRIVATE CHILD SOURCE'}.items():
        ws[cell]=value
    wb.save(Path('.tmp/daily-report-e2e')/f'spent-{name}.xlsx')`],
{ cwd: root, env: { ...process.env, PYTHONPATH: [path.join(root, 'backend'), path.join(root, 'backend/tests')].join(path.delimiter) } });

(async () => {
  const base = process.env.DAILY_TEST_URL || 'http://127.0.0.1:8019';
  const browser = await chromium.launch({ channel: process.env.DAILY_TEST_BROWSER || 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
  const errors = [], providerCalls = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => { if (/\/daily-reports\/[^/]+\/(fetch|analyze)$/.test(request.url())) providerCalls.push(request.url()); });
  const response = (day, suffix = '', method = 'GET') => page.waitForResponse(r => r.url().endsWith(`/api/daily-reports/${day}${suffix}`) && r.request().method() === method && r.status() === 200);
  const ready = () => expect(page.getByLabel('Báo cáo tuần', { exact: true })).toBeEnabled();
  const setDay = async day => {
    if (await page.getByLabel('Ngày báo cáo', { exact: true }).inputValue() === day) return;
    const loaded = response(day);
    await page.getByLabel('Ngày báo cáo', { exact: true }).fill(day);
    await page.getByLabel('Ngày báo cáo', { exact: true }).press('Tab');
    await loaded; await ready();
  };
  const upload = async (day, name) => {
    const loaded = response(day, '/upload', 'POST');
    await page.locator('input[type="file"]').setInputFiles(path.join(artifacts, `spent-${name}.xlsx`));
    const data = await (await loaded).json(); await ready(); return data;
  };
  const mark = async day => {
    const saved = response(day, '/draft', 'PUT');
    await page.getByLabel('Báo cáo tuần', { exact: true }).check();
    await saved; await ready();
  };
  const approve = async day => {
    const saved = response(day, '/draft', 'PUT');
    await page.getByRole('button', { name: 'Duyệt toàn bộ', exact: true }).click();
    await saved; await ready();
  };
  const publish = async day => {
    const saved = response(day, '/publish', 'POST');
    await page.getByRole('button', { name: 'Chốt báo cáo', exact: true }).click();
    const data = await (await saved).json(); await ready(); return data;
  };
  const login = async (tab, username) => {
    await tab.goto(`${base}/login`);
    await tab.locator('input:not([type="password"])').fill(username);
    await tab.locator('input[type="password"]').fill('DailyReport-test-123!');
    await tab.getByRole('button', { name: 'Login', exact: true }).click();
    await tab.waitForURL(url => !url.pathname.includes('login'));
    await tab.getByRole('link', { name: 'Daily Report', exact: true }).click();
  };
  try {
    await login(page, 'daily-pm'); await ready();
    await setDay('2026-12-18'); await mark('2026-12-18');
    const first = await upload('2026-12-18', 'before');
    const key = first.draft.tickets.find(ticket => ticket.aliases.includes('JP:8001')).key;
    const ticket = page.locator(`tbody.ticket-record[data-ticket-key="${key}"]`);
    const dev = ticket.locator('.comparison-phase').filter({ hasText: /^Dev:/ });
    await expect(dev).toContainText('Spent: — → 14h');
    await ticket.locator('.ticket-star').click();
    await approve('2026-12-18'); await publish('2026-12-18');

    await setDay('2026-12-24'); await upload('2026-12-24', 'middle');
    await approve('2026-12-24'); await publish('2026-12-24');
    await setDay('2026-12-25'); await upload('2026-12-25', 'after');
    await expect(dev).toContainText('Spent: 20h → 22h');
    await mark('2026-12-25');
    await expect(dev).toContainText('Dev: 68% → 76%');
    await expect(dev).toContainText('Spent: 14h → 22h');
    await expect(ticket.locator('.comparison-dates')).toContainText('2026-12-18 → 2026-12-25');
    await expect(ticket.locator('.ticket-toggle')).toHaveAttribute('aria-expanded', 'false');
    console.log('PASS report content shows spent and integer percentages together; weekly spent skips the intervening daily baseline');

    await ticket.locator('.ticket-toggle').click();
    const changes = ticket.getByTestId('task-progress-changes');
    await expect(changes.locator('tbody tr')).toHaveCount(2);
    const taskA = changes.locator('tbody tr').filter({ hasText: 'Fixture task A' });
    const taskB = changes.locator('tbody tr').filter({ hasText: 'Fixture task B' });
    await expect(taskA.locator('td').nth(2)).toHaveText('68% → 79%');
    await expect(taskA.locator('td').nth(3)).toHaveText('7h → 10,25h');
    await expect(taskA.locator('td').nth(4)).toHaveText('+3,25h');
    await expect(taskA.locator('.metric[data-changed="true"]')).toHaveCount(2);
    await expect(taskB.locator('.metric[data-changed="true"]')).toHaveCount(1);
    await expect(taskB.locator('td').nth(3)).toHaveText('7h → 9h');
    await expect(ticket.locator('.progress-table .spent-comparison').filter({ hasText: '14h → 22h' })).toContainText('+8h');
    await ticket.getByLabel('Ghi chú riêng của PM', { exact: true }).fill('SPENT PM PRIVATE');
    await approve('2026-12-25');
    const frozen = await publish('2026-12-25');
    assert.ok(!JSON.stringify(frozen).includes('SPENT PM PRIVATE'));
    assert.ok(!JSON.stringify(frozen).includes('PRIVATE CHILD SOURCE'));
    assert.ok(!JSON.stringify(frozen).includes('"tasks"'));
    const safe = Object.values(frozen.groups).flat().find(item => item.key === key);
    assert.equal(safe.stages.find(stage => stage.name === 'Dev').spent, 22);
    assert.equal(safe.task_changes.find(change => change.task_name === 'Fixture task A').spent, 10.25);
    console.log('PASS child-task table identifies percent/spent and spent-only changes; parent totals are kept separate; private notes stay out of shared payloads');

    await page.getByRole('button', { name: 'Trình bày ↗', exact: true }).click();
    const card = page.getByTestId('daily-presentation').locator(`details.ticket[data-ticket-key="${key}"]`);
    await card.locator(':scope > summary').click();
    await expect(card.getByTestId('task-progress-changes')).toBeVisible();
    await page.getByTestId('daily-language-toggle').click();
    await expect(card.getByRole('heading', { name: '子タスクの実績工数・進捗率の変更', exact: true })).toBeVisible();
    await expect(card.getByTestId('task-progress-changes').locator('tbody tr').filter({ hasText: 'Fixture task A' })).toContainText('7h → 10.25h');
    await page.screenshot({ path: path.join(artifacts, 'spent-task-changes-jp.png'), fullPage: true });
    await page.getByRole('button', { name: '準備に戻る', exact: true }).click();
    await page.getByTestId('daily-language-toggle').click();
    await upload('2026-12-25', 'later');
    assert.deepEqual(await (await page.request.get(`${base}/api/daily-reports/2026-12-25/presentation`)).json(), frozen);

    const memberContext = await browser.newContext();
    const member = await memberContext.newPage();
    member.on('pageerror', error => errors.push(error.message));
    await login(member, 'daily-member');
    const memberCard = member.getByTestId('daily-readonly').locator(`details.ticket[data-ticket-key="${key}"]`);
    await memberCard.locator(':scope > summary').click();
    await expect(memberCard.getByTestId('task-progress-changes')).toBeVisible();
    await expect(memberCard.getByTestId('task-progress-changes').locator('tbody tr').filter({ hasText: 'Fixture task A' })).toContainText('7h → 10,25h');
    await expect(member.locator('input, textarea')).toHaveCount(0);
    assert.ok(!(await member.locator('body').innerText()).includes('SPENT PM PRIVATE'));
    await memberContext.close();
    assert.deepEqual(errors, []); assert.deepEqual(providerCalls, []);
    console.log('PASS finalized child changes and spent values remain frozen after reimport; VI/JP and readonly viewing work without Box/Codex calls');
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, 'spent-failure.png'), fullPage: true });
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

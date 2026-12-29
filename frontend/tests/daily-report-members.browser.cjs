/* Run against a fresh daily_report_harness.py and the real frontend build.
   Only invented Estimate fixtures are used; no Box/Codex provider is contacted. */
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
from test_daily_report_members import member_bytes
for name,spent,pct,owner in [('before',7,.2,'An'),('middle',10.25,.2,'An'),('after',10.25,.3,'An'),('later',99,.9,'Other')]:
    wb=load_workbook(BytesIO(member_bytes(first=spent,owner=owner,second_owner=owner)))
    ws=wb.active
    for cell,value in {'D7':'Fixture story','E7':'Fixture task C','G7':8,'J7':pct,'M7':1,'S7':'Binh'}.items(): ws[cell]=value
    for cell,value in {'A9':'#120004','B9':'#8004','C9':'Fixture second parent','F9':2,'G9':8,'J9':.1,'L9':2,'M9':1,'S9':owner,'T9':'Open'}.items(): ws[cell]=value
    ws['J7'].number_format='0%'
    ws['J9'].number_format='0%'
    wb.save(Path('.tmp/daily-report-e2e')/f'members-{name}.xlsx')`],
{ cwd: root, env: { ...process.env, PYTHONPATH: [path.join(root, 'backend'), path.join(root, 'backend/tests')].join(path.delimiter) } });

(async () => {
  const base = process.env.DAILY_TEST_URL || 'http://127.0.0.1:8019';
  const browser = await chromium.launch({ channel: process.env.DAILY_TEST_BROWSER || 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1600, height: 1100 } });
  const errors = [], providerCalls = [], mutations = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (/\/daily-reports\/[^/]+\/(fetch|analyze)$/.test(request.url())) providerCalls.push(request.url());
    if (request.url().includes('/daily-reports/') && request.method() !== 'GET') mutations.push(request.url());
  });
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
    const imported = response(day, '/upload', 'POST');
    await page.locator('input[type="file"]').setInputFiles(path.join(artifacts, `members-${name}.xlsx`));
    const data = await (await imported).json(); await ready(); return data;
  };
  const mark = async day => {
    const saved = page.waitForResponse(r => r.url().endsWith(`/api/daily-reports/${day}/draft`) && r.request().method() === 'PUT' && r.status() === 200 && r.request().postDataJSON().is_weekly === true);
    await page.getByLabel('Báo cáo tuần', { exact: true }).check(); await saved; await ready();
  };
  const approve = async day => {
    const saved = response(day, '/draft', 'PUT');
    await page.getByRole('button', { name: 'Duyệt toàn bộ', exact: true }).click(); await saved; await ready();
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
  const memberTab = () => page.getByRole('tab', { name: 'Công việc theo member', exact: true });
  const board = page.getByTestId('member-work-view');
  const overview = board.getByTestId('member-ticket-overview');
  const summaries = overview.locator('tbody.member-group > tr.member-summary');
  const an = overview.locator('tbody.member-group[data-member="An"]');
  const anPrimary = an.locator('.member-summary').filter({ hasText: 'Fixture report' });
  const anSecond = an.locator('.member-summary').filter({ hasText: 'Fixture second parent' });
  const anToggle = anPrimary.locator('.member-toggle');
  const anTasks = an.locator('.member-task-table tbody tr');
  try {
    await login(page, 'daily-pm'); await ready();
    await setDay('2026-12-18');
    const first = await upload('2026-12-18', 'before');
    const key = first.draft.tickets.find(ticket => ticket.aliases.includes('JP:8001')).key;
    const beforeTabs = mutations.length;
    await memberTab().click();
    await expect(summaries).toHaveCount(4);
    await expect(overview.locator('tbody.member-group')).toHaveCount(3);
    await expect(an.locator('.member-name')).toHaveCount(1);
    await expect(an.locator('.member-name')).toHaveAttribute('rowspan', '2');
    await expect(an.locator('.member-summary')).toHaveCount(2);
    await expect(anPrimary.locator('.work-ticket')).toContainText('#8001');
    await expect(anPrimary.locator('.work-ticket')).toContainText('#8002');
    await expect(board).not.toContainText('120001');
    await expect(anPrimary.locator('.source-status,.task-total,.task-counts')).toHaveCount(0);
    await expect(board.locator('.member-detail-row')).toHaveCount(0);
    await expect(board.getByText('Fixture task A', { exact: true })).toHaveCount(0);
    await expect(overview.locator('tr.member-summary[data-work-status="uncompared"]')).toHaveCount(4);
    await board.getByLabel('Tìm member hoặc task', { exact: true }).fill('An');
    await expect(summaries).toHaveCount(2);
    await expect(overview.locator('tbody.member-group')).toHaveCount(1);
    await board.getByLabel('Tìm member hoặc task', { exact: true }).fill('no-matching-assignment');
    await expect(board.locator('.member-empty')).toBeVisible();
    await memberTab().press('ArrowLeft');
    await expect(page.getByRole('tab', { name: 'Tiến độ theo ticket', exact: true })).toHaveAttribute('aria-selected', 'true');
    const ticket = page.locator(`tbody.ticket-record[data-ticket-key="${key}"]`);
    await ticket.locator('.ticket-toggle').click();
    await ticket.locator('.editor-grid > div').first().getByLabel('Tình hình', { exact: true }).fill('Unsaved PM draft');
    await memberTab().click();
    await memberTab().press('ArrowLeft');
    await expect(ticket.locator('.editor-grid > div').first().getByLabel('Tình hình', { exact: true })).toHaveValue('Unsaved PM draft');
    await ticket.locator('.editor-grid > div').first().getByLabel('Tình hình', { exact: true }).fill('');
    assert.equal(mutations.length, beforeTabs);
    await mark('2026-12-18'); await approve('2026-12-18'); await publish('2026-12-18');
    console.log('PASS member grouping, no-baseline state, search, keyboard tabs and preserving unsaved ticket edits; tab changes do not mutate reports');

    await setDay('2026-12-24'); await upload('2026-12-24', 'middle');
    await approve('2026-12-24'); await publish('2026-12-24');
    await setDay('2026-12-25'); await upload('2026-12-25', 'after');
    await memberTab().click();
    await expect(anPrimary).toHaveAttribute('data-work-status', 'pending');
    await expect(anSecond).toHaveAttribute('data-work-status', 'pending');
    await expect(anTasks).toHaveCount(0);
    await mark('2026-12-25');
    await expect(board.locator('.member-intro')).toContainText('2026-12-18');
    await expect(anPrimary).toHaveAttribute('data-work-status', 'in_progress');
    await expect(anSecond).toHaveAttribute('data-work-status', 'pending');
    await expect(anToggle).toHaveAttribute('aria-expanded', 'false');
    await anToggle.click();
    await expect(an.locator('.member-name')).toHaveAttribute('rowspan', '3');
    await expect(an.locator('.member-name')).toHaveCount(1);
    await anSecond.locator('.member-toggle').click();
    await expect(an.locator('.member-name')).toHaveAttribute('rowspan', '4');
    await expect(an.locator('.member-detail-row > td[colspan="3"]')).toHaveCount(2);
    await anSecond.locator('.member-toggle').click();
    await expect(anTasks).toHaveCount(2);
    await expect(an.locator('.member-task-table tr[data-work-status="in_progress"]')).toHaveCount(1);
    await expect(an.locator('.member-task-table tr[data-work-status="pending"]')).toHaveCount(1);
    const taskA = anTasks.filter({ hasText: 'Fixture task A' });
    await expect(taskA).toContainText('7h → 10,25h');
    await expect(taskA.locator('.work-status')).toHaveCSS('color', 'rgb(29, 78, 216)');
    await expect(anTasks.filter({ hasText: 'Fixture task B' }).locator('.work-status')).toHaveCSS('color', 'rgb(146, 64, 14)');
    await expect(overview.locator('tbody.member-group[data-member="Binh"] > tr.member-summary')).toHaveAttribute('data-work-status', 'in_progress');
    await board.getByLabel('Lọc nhịp cập nhật', { exact: true }).selectOption('in_progress');
    await expect(summaries).toHaveCount(2);
    await expect(an.locator('.member-name')).toHaveAttribute('rowspan', '2');
    await board.getByLabel('Lọc nhịp cập nhật', { exact: true }).selectOption('pending');
    await expect(summaries).toHaveCount(2);
    await expect(an.locator('.member-name')).toHaveAttribute('rowspan', '1');
    await board.getByLabel('Lọc nhịp cập nhật', { exact: true }).selectOption('all');
    await expect(overview.locator('tbody.member-group[data-member="__unassigned"]')).toBeVisible();
    await board.locator('input[type="search"]').fill('Fixture task B');
    await expect(summaries).toHaveCount(1);
    await expect(an.locator('.member-name')).toHaveAttribute('rowspan', '2');
    await expect(anTasks).toHaveCount(2);
    await board.locator('input[type="search"]').fill('');
    await anToggle.click();
    await expect(an.locator('.member-name')).toHaveAttribute('rowspan', '2');
    await expect(board.locator('.member-detail-row')).toHaveCount(0);
    await page.screenshot({ path: path.join(artifacts, 'members-desktop.png'), fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    await page.screenshot({ path: path.join(artifacts, 'members-mobile.png'), fullPage: true });
    await page.setViewportSize({ width: 1600, height: 1100 });
    console.log('PASS weekly member view uses the weekly baseline, identifies spent-only and percent-only activity, keeps Pending tasks, filters clearly, and fits mobile');

    await approve('2026-12-25');
    const frozen = await publish('2026-12-25');
    assert.ok(!JSON.stringify(frozen).includes('PRIVATE CHILD'));
    await page.getByRole('button', { name: 'Trình bày ↗', exact: true }).click();
    await memberTab().click();
    await expect(anToggle).toHaveAttribute('aria-expanded', 'false');
    await anToggle.click();
    await expect(anTasks).toHaveCount(2);
    await page.getByTestId('daily-language-toggle').click();
    await expect(page.getByRole('tab', { name: '担当者別の作業', exact: true })).toHaveAttribute('aria-selected', 'true');
    await expect(an.locator('.member-task-table .work-status').filter({ hasText: '進行中' })).toHaveCount(1);
    await expect(an).toContainText('7h → 10.25h');
    await page.screenshot({ path: path.join(artifacts, 'members-presentation-jp.png'), fullPage: true });
    await page.getByRole('button', { name: '準備に戻る', exact: true }).click();
    await page.getByTestId('daily-language-toggle').click();
    await upload('2026-12-25', 'later');
    assert.deepEqual(await (await page.request.get(`${base}/api/daily-reports/2026-12-25/presentation`)).json(), frozen);

    const readerContext = await browser.newContext();
    const reader = await readerContext.newPage();
    const forbidden = [];
    reader.on('pageerror', error => errors.push(error.message));
    reader.on('request', request => { if (request.url().includes('/daily-reports/') && (request.method() !== 'GET' || !request.url().includes('/daily-reports/shared/'))) forbidden.push(request.url()); });
    await login(reader, 'daily-member');
    await reader.getByRole('tab', { name: 'Công việc theo member', exact: true }).click();
    const readerAn = reader.getByTestId('member-work-view').locator('tbody.member-group[data-member="An"]');
    const readerToggle = readerAn.locator('.member-summary').filter({ hasText: 'Fixture report' }).locator('.member-toggle');
    await expect(readerAn.locator('.member-name')).toHaveCount(1);
    await expect(readerAn.locator('.member-name')).toHaveAttribute('rowspan', '2');
    await expect(readerToggle).toHaveAttribute('aria-expanded', 'false');
    await expect(readerAn.locator('.member-detail-row')).toHaveCount(0);
    await readerToggle.click();
    await expect(readerAn.locator('.member-task-table tbody tr')).toHaveCount(2);
    await expect(reader.getByRole('button', { name: 'Duyệt toàn bộ', exact: true })).toHaveCount(0);
    await expect(reader.locator('textarea, input[type="file"]')).toHaveCount(0);
    assert.deepEqual(forbidden, []);
    await readerContext.close();
    assert.deepEqual(errors, []); assert.deepEqual(providerCalls, []);
    console.log('PASS customer presentation/readonly VI-JP member views use frozen assignments after reimport; no private notes, draft requests or browser errors');
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, 'members-failure.png'), fullPage: true });
    throw error;
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

/* Use a fresh harness with DAILY_TEST_LOCAL_CODEX=1. Starts the real Local Server
   against an invented CLI; no provider, auth token or personal workbook is used. */
const { chromium } = require('../../.tmp/daily-report-tools/node_modules/playwright');
const { expect } = require('../../.tmp/daily-report-tools/node_modules/@playwright/test');
const assert = require('node:assert/strict');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const root = path.resolve(__dirname, '../..');
const artifacts = path.join(root, '.tmp/daily-report-e2e');
fs.mkdirSync(artifacts, { recursive: true });
const modeFile = path.join(artifacts, 'codex-mode.txt');
const callsFile = path.join(artifacts, 'codex-calls.jsonl');
fs.writeFileSync(modeFile, 'success');
fs.writeFileSync(callsFile, '');
const launcher = path.join(artifacts, 'fixture-codex.cmd');
fs.writeFileSync(launcher, `@"${process.execPath}" "${path.join(root, 'local-server/tests/fixtures/daily-report-codex.cjs')}" %*\r\n`);
execFileSync(path.join(root, '.venv/Scripts/python.exe'), ['-c', "from pathlib import Path; from app.modules.daily_report.sample import sample_bytes; Path('.tmp/daily-report-e2e/codex-source.xlsx').write_bytes(sample_bytes())"], { cwd: root, env: { ...process.env, PYTHONPATH: path.join(root, 'backend') } });

(async () => {
  const base = process.env.DAILY_TEST_URL || 'http://127.0.0.1:8019';
  const local = spawn(process.execPath, ['local-server/server.cjs'], { cwd: root, windowsHide: true, stdio: 'pipe', env: {
    ...process.env, CONTRACK_CODEX_COMMAND: launcher, CONTRACK_CODEX_AUTO_BOOTSTRAP: 'false',
    CODEX_HOME: path.join(artifacts, 'existing-fixture-auth'),
    CONTRACK_TEST_CODEX_MODE_FILE: modeFile, CONTRACK_TEST_CODEX_CALLS_FILE: callsFile,
    CONTRACK_LOCAL_DATA_DIR: path.join(artifacts, 'codex-fixture-settings'),
    CONTRACK_LOCAL_SERVER_PORT: '33219', CONTRACK_LOCAL_SERVER_HOST: '127.0.0.1'
  } });
  let output = '';
  local.stdout.on('data', value => { output += value; });
  local.stderr.on('data', value => { output += value; });
  const browser = await chromium.launch({ channel: 'chrome', headless: true });
  const page = await browser.newPage({ viewport: { width: 1500, height: 1000 } });
  await page.route('**/config.js', route => route.fulfill({ contentType: 'application/javascript', body: 'window.CONTRACK_CONFIG = { nodeServerBase: "http://127.0.0.1:33219" };' }));
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  try {
    await expect.poll(async () => { try { return (await fetch('http://127.0.0.1:33219/daily-report/codex/health')).ok; } catch { return false; } }).toBe(true);
    await page.goto(`${base}/login`);
    await page.locator('input:not([type="password"])').fill('daily-pm');
    await page.locator('input[type="password"]').fill('DailyReport-test-123!');
    await page.getByRole('button', { name: 'Login', exact: true }).click();
    await page.waitForURL(url => !url.pathname.includes('login'));
    const saved = await page.request.put(`${base}/api/users/me/settings`, { data: { document_translation: { model: 'saved-fixture-model', reasoning_effort: 'low' } } });
    assert.equal(saved.status(), 200);
    await page.reload();
    await page.getByRole('link', { name: 'Daily Report', exact: true }).click();
    await expect(page.locator('input[type="file"]')).toBeEnabled();
    const day = await page.getByLabel('Ngày báo cáo', { exact: true }).inputValue();
    const url = `${base}/api/daily-reports/${day}`;
    const imported = page.waitForResponse(response => response.url() === `${url}/upload` && response.status() === 200);
    await page.locator('input[type="file"]').setInputFiles(path.join(artifacts, 'codex-source.xlsx'));
    await imported;
    const initial = await (await page.request.get(url)).json();
    assert.equal(initial.codex_configured, false);
    const analyze = () => page.getByRole('button', { name: 'Phân tích bản nháp', exact: true });
    const queued = page.waitForResponse(response => response.url().endsWith('/daily-report/codex/review') && response.status() === 202);
    await analyze().click(); await queued;
    await page.reload();
    await page.getByRole('button', { name: /Rà soát cùng Codex/ }).click();
    await expect(page.locator('.analysis-job').first()).toContainText('Hoàn tất', { timeout: 15000 });
    await expect(page.locator('.suggestion')).toContainText('Fixture VI review');
    const reviewed = await (await page.request.get(url)).json();
    assert.deepEqual(reviewed.draft, initial.draft);
    const call = JSON.parse(fs.readFileSync(callsFile, 'utf8').trim());
    assert.equal(call.model, 'saved-fixture-model');
    assert.equal(call.codex_home, path.join(artifacts, 'existing-fixture-auth'));
    assert.ok(call.args.includes('model_reasoning_effort="low"'));
    assert.equal(call.args[call.args.indexOf('--sandbox') + 1], 'read-only');
    assert.equal(reviewed.jobs[0].executor, 'local');
    assert.equal(reviewed.jobs[0].stale, false);
    console.log('PASS real UI → backend job → Local Server → CLI → validated result, reused saved model/auth home, page reload recovery, no draft mutation');

    fs.writeFileSync(modeFile, 'invalid');
    await analyze().click();
    await expect(page.locator('.analysis-job').first()).toContainText('Thất bại', { timeout: 15000 });
    await expect(page.locator('.analysis-job').first()).toContainText('không hợp lệ');
    assert.equal((await page.locator('body').innerText()).includes('PRIVATE'), false);
    await expect(analyze()).toBeEnabled();
    const unavailable = await page.request.get('http://127.0.0.1:33219/daily-report/codex/health?model=gpt-5.5&reasoning_effort=medium');
    assert.equal((await unavailable.json()).error, 'model_unavailable');
    fs.writeFileSync(modeFile, 'auth');
    await analyze().click();
    await expect(page.locator('.alert.danger').first()).toContainText('chưa sẵn sàng');
    assert.equal((await (await page.request.get(url)).json()).jobs.length, 2);
    await page.getByTestId('daily-language-toggle').click();
    await expect(page.locator('#daily-codex-panel')).toContainText('Local Serverの既存Codex CLI接続');
    await expect(page.locator('.analysis-job').first()).toContainText('無効');
    await page.screenshot({ path: path.join(artifacts, 'codex-local-review.png'), fullPage: true });
    assert.deepEqual(errors, []);
    console.log('PASS invalid JSON is retryable, no CLI output leak, unauthenticated CLI creates no orphan backend job, VI/JP messages');
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, 'codex-local-failure.png'), fullPage: true });
    console.error(output);
    throw error;
  } finally {
    await browser.close();
    if (local.exitCode === null && !local.signalCode) {
      const exited = new Promise(resolve => local.once('exit', resolve));
      local.kill(); await exited;
    }
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

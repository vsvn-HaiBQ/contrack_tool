/* Isolated web harness. Real login/OAuth start, simulated Box token status and
   existing local callback helper; no external Box account is contacted. */
const { chromium } = require("../../.tmp/daily-report-tools/node_modules/playwright");
const { expect } = require("../../.tmp/daily-report-tools/node_modules/@playwright/test");
const assert = require("node:assert/strict");

(async () => {
  const base = process.env.DAILY_TEST_URL || "http://127.0.0.1:8019";
  const browser = await chromium.launch({ channel: process.env.DAILY_TEST_BROWSER || "chrome", headless: true });
  const context = await browser.newContext();
  let redirectBase;
  let connected = true;
  const authorizeQueries = [], errors = [], localWrites = [], oauthStarts = [];
  await context.route('**/config.js', route => route.fulfill({ contentType: 'application/javascript',
    body: `window.CONTRACK_CONFIG = ${JSON.stringify({ apiBase: '/api', boxRedirectBase: redirectBase })};` }));
  await context.route('**/api/box/authenticate', route => route.fulfill({ json: {
    configured: true, connected, authorization_required: !connected,
    message: connected ? 'Existing Box connection' : 'Box authorization required', token_expires_at: null
  } }));
  await context.route('https://account.box.com/**', route => {
    authorizeQueries.push(new URL(route.request().url()).searchParams);
    return route.fulfill({ contentType: 'text/html', body: '<title>Local Box authorization fixture</title>' });
  });
  await context.route('http://127.0.0.1:3219/**', route => {
    const request = route.request();
    const headers = { 'Access-Control-Allow-Origin': base, 'Access-Control-Allow-Methods': 'GET,PUT,OPTIONS', 'Access-Control-Allow-Headers': 'content-type' };
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    if (request.method() === 'PUT') localWrites.push([decodeURIComponent(new URL(request.url()).pathname), request.postDataJSON().value]);
    return route.fulfill({ headers, json: { ok: true, value: null } });
  });
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => { if (request.url().endsWith('/box/oauth/start')) oauthStarts.push(request.postDataJSON()); });
  try {
    await page.goto(`${base}/login`);
    await page.locator('input:not([type="password"])').fill('daily-pm');
    await page.locator('input[type="password"]').fill('DailyReport-test-123!');
    await page.getByRole('button', { name: 'Login', exact: true }).click();
    await page.waitForURL(url => !url.pathname.includes('login'));
    assert.equal((await page.request.put(`${base}/api/box/settings`, { data: { client_id: 'test-client' } })).status(), 200);
    await page.getByRole('link', { name: 'Daily Report', exact: true }).click();
    await page.getByRole('button', { name: 'Cấu hình nguồn', exact: true }).click();
    await page.getByRole('button', { name: 'Kết nối Box', exact: true }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Đang dùng kết nối Box hiện có' })).toBeVisible();
    assert.equal(oauthStarts.length, 0);
    assert.equal(localWrites.length, 0);
    assert.equal(authorizeQueries.length, 0);
    console.log('PASS Daily Report reuses existing Box connection without starting OAuth or configuring a separate callback');

    connected = false;
    const opened = page.waitForEvent('popup');
    await page.getByRole('button', { name: 'Kết nối Box', exact: true }).click();
    const popup = await opened;
    await popup.waitForURL(url => url.hostname === 'account.box.com');
    assert.deepEqual(localWrites, [['/settings/box.oauth.backend_base', base], ['/settings/box.oauth.callback_path', '/api/box/oauth/callback']]);
    assert.deepEqual(oauthStarts, [{ redirect_uri: 'http://127.0.0.1:3219/box/oauth/callback' }]);
    assert.equal(authorizeQueries[0].get('redirect_uri'), 'http://127.0.0.1:3219/box/oauth/callback');
    await popup.close();
    console.log('PASS reauthorization uses the same local callback proxy and Box app as Build Source, not the LAN HTTP callback');

    redirectBase = 'https://contrack.example.test';
    await page.reload();
    await page.getByRole('button', { name: 'Cấu hình nguồn', exact: true }).click();
    const httpsOpened = page.waitForEvent('popup');
    await page.getByRole('button', { name: 'Kết nối Box', exact: true }).click();
    const httpsPopup = await httpsOpened;
    await httpsPopup.waitForURL(url => url.hostname === 'account.box.com');
    assert.equal(authorizeQueries[1].get('redirect_uri'), 'https://contrack.example.test/api/box/oauth/callback');
    assert.equal(localWrites.length, 2);
    await httpsPopup.close();
    await page.getByTestId('daily-language-toggle').click();
    await expect(page.getByRole('status').filter({ hasText: '開いたウィンドウでBox認証を完了' })).toBeVisible();
    assert.deepEqual(errors, []);
    console.log('PASS existing HTTPS override remains supported; VI/JP messages work; no browser runtime errors');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });

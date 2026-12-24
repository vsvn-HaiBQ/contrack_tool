/* Run against backend/tests/daily_report_harness.py and the real Vite build.
   See docs/daily-report-vi.md. All report mutations use the normal UI. */
const { chromium } = require("../../.tmp/daily-report-tools/node_modules/playwright");
const { expect } = require("../../.tmp/daily-report-tools/node_modules/@playwright/test");
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const artifacts = path.join(root, ".tmp/daily-report-e2e");
fs.mkdirSync(artifacts, { recursive: true });
const python = process.env.DAILY_TEST_PYTHON || path.join(root, ".venv/Scripts/python.exe");
execFileSync(python, ["-c", `from pathlib import Path
from app.modules.daily_report.sample import sample_bytes
p=Path('.tmp/daily-report-e2e')
for name,dev in [('before',.68),('after',.76),('later',.95)]:
    (p/(name+'.xlsx')).write_bytes(sample_bytes(dev))`], { cwd: root, env: { ...process.env, PYTHONPATH: path.join(root, "backend") } });

(async () => {
  const browser = await chromium.launch({ channel: process.env.DAILY_TEST_BROWSER || "chrome", headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
  const errors = [];
  const mutations = [];
  page.on("pageerror", e => errors.push(e.message));
  page.on("request", r => { if (r.url().includes("/daily-reports/") && r.method() !== "GET") mutations.push(r.url()); });
  const base = process.env.DAILY_TEST_URL || "http://127.0.0.1:8019";
  const expectVisible = async (locator) => { await locator.waitFor({ state: "visible" }); };
  const response = (part, method = "POST") => page.waitForResponse(r => r.url().includes(`/daily-reports/${part}`) && r.request().method() === method && r.status() < 400);
  const setDay = async (day) => { const loaded = response(day, "GET"); await page.getByLabel("Ngày báo cáo", { exact: true }).fill(day); await page.getByLabel("Ngày báo cáo", { exact: true }).press("Tab"); await loaded; await expect(page.locator('input[type="file"]')).toBeEnabled(); };
  const upload = async (day, name) => { await expect(page.locator('input[type="file"]')).toBeEnabled(); const loaded = response(`${day}/upload`); await page.locator('input[type="file"]').setInputFiles(path.join(artifacts, `${name}.xlsx`)); await loaded; await expect(page.locator('input[type="file"]')).toBeEnabled(); };
  const save = async (day) => { const saved = response(`${day}/draft`, "PUT"); await page.getByRole("button", { name: /Lưu nháp/ }).click(); await saved; };
  try {
    await page.goto(`${base}/login`);
    await page.locator('input:not([type="password"])').fill("daily-pm");
    await page.locator('input[type="password"]').fill("DailyReport-test-123!");
    await page.getByRole("button", { name: "Login", exact: true }).click();
    await page.waitForURL(url => !url.pathname.includes("login"));
    // Go through the real permission-aware menu after login.
    await page.getByRole("link", { name: "Daily Report", exact: true }).click();
    await expectVisible(page.getByTestId("daily-prepare"));
    const initialMutations = mutations.length;
    await page.getByTestId("daily-language-toggle").click();
    await expectVisible(page.getByRole("heading", { name: "日次報告", exact: true }));
    await expectVisible(page.getByLabel("報告日", { exact: true }));
    assert.equal(mutations.length, initialMutations);
    await page.reload();
    await expectVisible(page.getByRole("heading", { name: "日次報告", exact: true }));
    await page.getByTestId("daily-language-toggle").click();
    await expectVisible(page.getByLabel("Ngày báo cáo", { exact: true }));
    console.log("PASS VI/JP preparation controls and language persistence without data mutations");
    await setDay("2026-12-23");
    await upload("2026-12-23", "before");
    const notStarted = page.locator("tbody.ticket-record").filter({ hasText: "#12003" });
    await expect(notStarted).toHaveAttribute("data-report-group", "new");
    await expect(notStarted.locator(".group-toggle")).toContainText("Chưa tiến hành");
    await expect(page.getByTestId("ticket-report-table").getByRole("columnheader", { name: "Thay đổi", exact: true })).toHaveCount(0);
    await expect(notStarted.locator('[data-phase="Dev"] .progress-values')).toHaveText("— → Chưa tiến hành");
    await notStarted.locator(".ticket-toggle").click();
    await expect(notStarted.locator(".progress-table tbody tr").first().locator("td").nth(1)).toHaveText("— → Chưa tiến hành");
    await notStarted.locator(".ticket-toggle").click();
    await notStarted.locator(".ticket-star").click();
    await expect(notStarted).toHaveAttribute("data-report-group", "confirm");
    await notStarted.locator(".ticket-star").click();
    await expect(notStarted).toHaveAttribute("data-report-group", "new");
    await expect(notStarted.locator(".status-label")).toHaveText("New");
    console.log("PASS New has its own Not started group; star/unstar restores the correct group");
    const pending = page.locator("tbody.ticket-record").filter({ hasText: "#8568" });
    await expect(pending).toHaveAttribute("data-report-group", "pending");
    await expect(pending.locator(".ticket-summary > td").first().locator(".ticket-star")).toHaveAttribute("aria-pressed", "false");
    await pending.locator(".ticket-star").click();
    await expect(pending).toHaveAttribute("data-report-group", "confirm");
    await expect(page.locator("tbody.ticket-record").first()).toHaveAttribute("data-report-group", "confirm");
    await expect(pending.locator(".ticket-star")).toHaveAttribute("aria-pressed", "true");
    await expect(pending.locator(".ticket-body")).toHaveCount(0);
    await pending.locator(".ticket-star").click();
    await expect(pending).toHaveAttribute("data-report-group", "pending");
    await expect(pending.locator(".status-label")).toHaveText("Pending");
    await pending.locator(".ticket-star").click();
    await pending.locator(".ticket-toggle").click();
    await pending.locator(".editor-grid > div").first().getByLabel("Tình hình", { exact: true }).fill("Chờ VSJP quyết định phần bổ sung 40h");
    await pending.locator(".editor-grid > div").nth(1).getByLabel("状況", { exact: true }).fill("VSJPの追加40時間の判断待ち");
    await pending.getByLabel("Ghi chú riêng của PM").fill("PM PRIVATE browser test");
    await pending.getByLabel("PM duyệt nội dung cho khách").check();
    await pending.getByRole("button", { name: "+ Việc cần theo dõi" }).click();
    await page.getByLabel("Câu hỏi / quyết định cần chốt").fill("VSJP xác nhận phần bổ sung 40h?");
    const followSaved = response("2026-12-23/followups");
    await page.getByRole("button", { name: "Lưu việc theo dõi", exact: true }).click();
    await followSaved;
    await expect(pending.locator(".ticket-star")).toHaveAttribute("aria-pressed", "true");
    console.log("PASS first-column star moves Pending to confirm once, unstar restores Pending, save retains priority");
    const published = response("2026-12-23/publish");
    await page.getByRole("button", { name: "Chốt báo cáo", exact: true }).click();
    await published;
    await expectVisible(page.getByText("Đã chốt báo cáo. Có thể mở Trình bày."));
    await page.getByRole("button", { name: "Trình bày ↗" }).click();
    const present = page.getByTestId("daily-presentation");
    await expectVisible(present);
    assert.deepEqual(await present.locator(".present-group").evaluateAll(items => items.map(item => item.dataset.reportGroup)), ["confirm", "active", "pending", "new", "done"]);
    await expect(present.locator('.present-group[data-report-group="new"] .group-title')).toContainText("Chưa tiến hành");
    await expect(present.locator('.present-group[data-report-group="new"] details.ticket')).toHaveCount(1);
    await expect(present.locator('.present-group[data-report-group="active"] details.ticket')).toHaveCount(1);
    const presentedNew = present.locator('.present-group[data-report-group="new"] details.ticket');
    await presentedNew.locator(":scope > summary").click();
    await expect(presentedNew.locator(".progress-table tbody tr").first().locator("td").nth(1)).toHaveText("— → Chưa tiến hành");
    await expect(present.locator('.present-group[data-report-group="done"] > details')).not.toHaveAttribute("open");
    assert.equal(await present.locator("details.ticket").filter({ hasText: "JP:8568" }).count(), 1);
    assert.match(await present.locator(".present-group").first().innerText(), /Pending/);
    assert.ok(!(await present.innerText()).includes("PM PRIVATE"));
    assert.equal(await present.locator(".warning, .analysis-job, .update_checks").count(), 0);
    await page.getByRole("button", { name: "日本語", exact: true }).click();
    await expect(present.locator('.present-group[data-report-group="new"] .group-title')).toContainText("未着手");
    await expect(presentedNew.locator(".progress-table tbody tr").first().locator("td").nth(1)).toHaveText("— → 未着手");
    await expectVisible(present.getByText("VSJPの追加40時間の判断待ち", { exact: true }));
    await page.screenshot({ path: path.join(artifacts, "presentation-jp.png"), fullPage: true });
    await page.getByRole("button", { name: "準備に戻る", exact: true }).click();
    await expectVisible(page.getByRole("heading", { name: "日次報告", exact: true }));
    await page.getByTestId("daily-language-toggle").click();
    await expectVisible(page.getByLabel("Ngày báo cáo", { exact: true }));
    console.log("PASS pinned Pending appears once; approved VI/JP presentation excludes internal data");

    await setDay("2026-12-24");
    await upload("2026-12-24", "after");
    const nextPending = page.locator("tbody.ticket-record").filter({ hasText: "#8568" });
    const nextPendingBody = nextPending.locator(".ticket-body");
    await expectVisible(nextPendingBody.getByText("68% → 76%", { exact: true }));
    await expectVisible(nextPendingBody.getByText("+8 điểm %", { exact: true }));
    await expectVisible(nextPendingBody.getByText("50% → 50%", { exact: true }));
    assert.match(await page.locator(".source-line").innerText(), /2026-12-23/);
    await expect(page.locator('tbody.ticket-record[data-report-group="new"] [data-phase="Dev"] .progress-values')).toHaveText("Chưa tiến hành → Chưa tiến hành");
    console.log("PASS baseline date and per-stage +8 / unchanged 0 point deltas");

    const testing = page.locator("tbody.ticket-record").filter({ hasText: "#8569" });
    await expect(testing.locator(".status-label")).toHaveText("Testing");
    await expect(testing.locator('[data-phase="Dev"] .progress-values')).toHaveText("100% → 100%");
    await testing.locator(".ticket-toggle").click();
    assert.equal(await testing.locator(".alert").count(), 0);
    assert.equal(await page.locator(".warning").count(), 0);
    console.log("PASS Dev 100% + Testing valid; unchanged progress is not a missed-update accusation");

    await expectVisible(page.getByText("VSJP xác nhận phần bổ sung 40h?", { exact: true }));
    await page.getByRole("button", { name: "Cập nhật kết quả", exact: true }).click();
    await page.locator(".follow-form").getByLabel("Trạng thái").selectOption("resolved");
    await page.getByLabel("Kết quả PM ghi nhận").fill("VSJP đã đồng ý bổ sung 40h");
    const outcomeSaved = response("2026-12-24/followups/", "PUT");
    await page.getByRole("button", { name: "Lưu việc theo dõi", exact: true }).click();
    await outcomeSaved;
    await expectVisible(page.getByText(/VSJP đã đồng ý bổ sung 40h/));
    console.log("PASS open VSJP follow-up carries forward and records PM outcome");

    const boxFailed = response("2026-12-24/fetch");
    await page.getByRole("button", { name: "Lấy tiến độ từ Box", exact: true }).click();
    await boxFailed;
    await expectVisible(page.getByRole("alert").filter({ hasText: "Đang giữ bản đã lưu" }));
    await expectVisible(nextPendingBody.getByText("68% → 76%", { exact: true }));
    const analyzed = response("2026-12-24/analyze");
    await page.getByRole("button", { name: "Phân tích bản nháp", exact: true }).click();
    await analyzed;
    await expectVisible(page.locator(".analysis-job").getByText(/Phân tích Codex lỗi hoặc quá hạn/));
    await nextPending.locator(".editor-grid > div").first().getByLabel("Tình hình", { exact: true }).fill("PM tiếp tục chuẩn bị khi Box/Codex lỗi");
    const beforeSwitch = mutations.length;
    await page.getByTestId("daily-language-toggle").click();
    await expectVisible(page.getByRole("alert").filter({ hasText: "保存済みデータを表示" }));
    await expectVisible(page.locator(".analysis-job").getByText(/Codexの分析が失敗/));
    assert.equal(await nextPending.locator(".editor-grid > div").first().getByLabel("Tình hình", { exact: true }).inputValue(), "PM tiếp tục chuẩn bị khi Box/Codex lỗi");
    assert.equal(mutations.length, beforeSwitch);
    await page.screenshot({ path: path.join(artifacts, "prepare-jp.png"), fullPage: true });
    await page.getByTestId("daily-language-toggle").click();
    await expectVisible(page.getByLabel("Ngày báo cáo", { exact: true }));
    await save("2026-12-24");
    await page.screenshot({ path: path.join(artifacts, "prepare.png"), fullPage: true });
    console.log("PASS Box and actual missing-CLI failures keep data usable and manually editable");

    await setDay("2026-12-23");
    await upload("2026-12-23", "later");
    await page.getByRole("button", { name: "Trình bày ↗" }).click();
    await expectVisible(page.getByTestId("daily-presentation"));
    const frozen = page.getByTestId("daily-presentation").locator("details.ticket").filter({ hasText: "JP:8568" });
    await expectVisible(frozen.getByText("— → 68%", { exact: true }));
    assert.ok(!(await frozen.innerText()).includes("95%"));
    console.log("PASS post-finalization import keeps original 68% in customer presentation");
    // Published reports using four or six groups keep their original grouping.
    await page.getByRole("button", { name: "Về chuẩn bị", exact: true }).click();
    let legacyMode = "four";
    await page.route("**/daily-reports/2026-12-23/presentation", async route => {
      const response = await route.fetch();
      const data = await response.json();
      const groups = data.groups;
      const legacyGroups = legacyMode === "four"
        ? { confirm: groups.confirm, active: [...groups.active, ...groups.new], pending: groups.pending, done: groups.done }
        : { detail: groups.confirm, updated: groups.active, pending: groups.pending, unchanged: [], done: groups.done, new: groups.new };
      await route.fulfill({ response, json: { ...data, groups: legacyGroups } });
    });
    await page.getByRole("button", { name: "Trình bày ↗" }).click();
    await expect(page.getByTestId("daily-presentation").locator(".present-group")).toHaveCount(4);
    await expect(page.getByTestId("daily-presentation").locator('.present-group[data-report-group="active"] details.ticket')).toHaveCount(2);
    await expectVisible(page.getByTestId("daily-presentation").getByText("— → 68%", { exact: true }));
    await page.getByRole("button", { name: "Về chuẩn bị", exact: true }).click();
    legacyMode = "six";
    await page.getByRole("button", { name: "Trình bày ↗" }).click();
    await expect(page.getByTestId("daily-presentation").locator(".present-group")).toHaveCount(6);
    await expect(page.getByTestId("daily-presentation").locator(".group-title").first()).toContainText("Cần báo cáo chi tiết");
    await expect(page.getByTestId("daily-presentation").locator('.present-group[data-report-group="new"] > details')).not.toHaveAttribute("open");
    await expectVisible(page.getByTestId("daily-presentation").getByText("— → 68%", { exact: true }));
    console.log("PASS legacy four-group and six-group published snapshots keep their saved groups");
    assert.deepEqual(errors, []);
    console.log("PASS no browser runtime errors");
  } catch (error) {
    await page.screenshot({ path: path.join(artifacts, "failure.png"), fullPage: true });
    console.error(await page.locator("body").innerText());
    throw error;
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });

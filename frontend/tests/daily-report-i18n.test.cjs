const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

function load(storage) {
  const source = fs.readFileSync(path.join(__dirname, "../src/modules/daily_report/i18n.ts"), "utf8");
  const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } });
  const module = { exports: {} };
  vm.runInNewContext(outputText, { module, exports: module.exports, localStorage: storage });
  return module.exports;
}

test("Daily Report has VI/JP labels for preparation, review and presentation controls", () => {
  const { translate } = load();
  assert.equal(translate("vi", "Nhập workbook"), "Nhập workbook");
  assert.equal(translate("jp", "Nhập workbook"), "Excelを読み込む");
  assert.equal(translate("jp", "Ngày báo cáo"), "報告日");
  assert.equal(translate("jp", "Báo cáo tuần"), "週次報告");
  assert.equal(translate("jp", "Mốc tuần:"), "前回の週次報告：");
  assert.equal(translate("jp", "Chưa có báo cáo tuần đã chốt trước ngày này"), "この日より前の確定済み週次報告はありません");
  assert.equal(translate("jp", "PM duyệt nội dung cho khách"), "お客様向け内容をPMが承認");
  assert.equal(translate("jp", "Duyệt toàn bộ"), "すべて承認");
  assert.equal(translate("jp", "Đã duyệt và lưu toàn bộ ticket của ngày báo cáo."), "報告日のすべてのチケットを承認・保存しました。");
  assert.equal(translate("jp", "Trình bày ↗"), "プレゼンテーション ↗");
  assert.equal(translate("jp", "Báo cáo đã chốt"), "確定済み報告");
  assert.equal(translate("jp", "Người lập"), "作成者");
  assert.equal(translate("jp", "Mở ticket trên Redmine"), "Redmineでチケットを開く");
  assert.match(translate("jp", "Box yêu cầu callback HTTPS cho địa chỉ server. Cấu hình boxRedirectBase bằng URL HTTPS đang hoạt động và đăng ký đúng URL callback trong Box Developer Console."), /HTTPS.*boxRedirectBase/);
  assert.equal(translate("jp", "Tab mới"), "新しいタブ");
  assert.equal(translate("jp", "Ưu tiên confirm"), "優先確認");
  assert.equal(translate("jp", "Bỏ ưu tiên confirm"), "優先確認を解除");
  assert.equal(translate("jp", "Đang tiến hành"), "進行中");
  assert.equal(translate("jp", "Chưa tiến hành"), "未着手");
  assert.equal(translate("jp", "Pending"), "保留");
  assert.equal(translate("jp", "Đã xong"), "完了");
  assert.match(translate("jp", "Chưa thấy thay đổi"), /確認/);
});

test("Japanese validation messages keep the actual sheet, field and warning count", () => {
  const { translate } = load();
  assert.equal(translate("jp", "Ticket ưu tiên chưa được PM duyệt (bấm Duyệt toàn bộ): JP:8568 / VN:12001"), "優先チケットがPM未承認です。「すべて承認」を押してください：JP:8568 / VN:12001");
  assert.equal(translate("jp", "Không tìm thấy sheet: Estimate"), "シートが見つかりません：Estimate");
  assert.equal(translate("jp", "Còn 3 cảnh báo cần PM ghi kết quả xác minh"), "PMの確認結果が必要な警告が3件あります");
  assert.match(translate("jp", "Không đọc được percent; cần kiểm tra giá trị và định dạng ô"), /^進捗率/);
  assert.match(translate("jp", "Value error, Record an outcome before closing a follow-up"), /結果を記録/);
});

test("translation leaves source text, ticket codes and numeric values intact", () => {
  const { translate } = load();
  for (const value of ["Estimate!F12", "VSJP #8568 / VSVN #12001", "68% → 76% (+8)", "Ghi chú thực tế: giữ nguyên tiến độ", "お客様の確認待ち"]) {
    assert.equal(translate("jp", value), value);
    assert.equal(translate("vi", value), value);
  }
});

test("language choice persists using a Daily Report specific browser key", () => {
  const values = new Map();
  const storage = { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value) };
  const { readReportLanguage, saveReportLanguage } = load(storage);
  assert.equal(readReportLanguage(), "vi");
  saveReportLanguage("jp");
  assert.equal(readReportLanguage(), "jp");
  assert.equal(values.get("contrack.daily-report.language"), "jp");
  saveReportLanguage("vi");
  assert.equal(readReportLanguage(), "vi");
});

test("disabled browser storage does not block language switching", () => {
  const { readReportLanguage, saveReportLanguage } = load({ getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); } });
  assert.equal(readReportLanguage(), "vi");
  assert.doesNotThrow(() => saveReportLanguage("jp"));
});

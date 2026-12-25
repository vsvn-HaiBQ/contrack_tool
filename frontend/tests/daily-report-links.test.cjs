const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");

const source = fs.readFileSync(path.join(__dirname, "../src/modules/daily_report/ticketLinks.ts"), "utf8");
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } });
const loaded = { exports: {} };
new Function("module", "exports", outputText)(loaded, loaded.exports);
const { redmineTicketUrl } = loaded.exports;

test("ticket links choose the correct JP/VN server and preserve Redmine installation paths", () => {
  const hosts = { redmine_jp_host: " https://jp.example.test/redmine/ ", redmine_vn_host: "http://vn.example.test:8080/" };
  assert.equal(redmineTicketUrl("JP:8568", hosts), "https://jp.example.test/redmine/issues/8568");
  assert.equal(redmineTicketUrl("VN:12001", hosts), "http://vn.example.test:8080/issues/12001");
  assert.equal(redmineTicketUrl("JP:6835", hosts), "https://jp.example.test/redmine/issues/6835");
  assert.equal(redmineTicketUrl("JP:8076", hosts), "https://jp.example.test/redmine/issues/8076");
});

test("missing hosts and invalid ticket codes do not produce guessed destinations", () => {
  assert.equal(redmineTicketUrl("VN:12001", { redmine_jp_host: "https://jp.example.test" }), null);
  assert.equal(redmineTicketUrl("JP:8568", {}), null);
  for (const alias of ["JP:0", "JP:../admin", "VN:12?key=x", "OTHER:123", "JP:", "https://example.test/issues/1"]) {
    assert.equal(redmineTicketUrl(alias, { redmine_jp_host: "https://jp.example.test", redmine_vn_host: "https://vn.example.test" }), null);
  }
});

test("ticket navigation accepts only HTTP/HTTPS hosts and omits credentials and URL parameters", () => {
  for (const host of ["javascript:alert(1)", "data:text/html,test", "file:///tmp/test", "//jp.example.test", "not a url", "https://user:password@jp.example.test"]) {
    assert.equal(redmineTicketUrl("JP:8568", { redmine_jp_host: host }), null);
  }
  assert.equal(redmineTicketUrl("JP:8568", { redmine_jp_host: "https://jp.example.test/redmine/?key=secret#section" }), "https://jp.example.test/redmine/issues/8568");
});

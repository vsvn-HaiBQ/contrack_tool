const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

const source = fs.readFileSync(path.join(__dirname, "../src/modules/daily_report/grouping.ts"), "utf8");
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } });
const loaded = { exports: {} };
vm.runInNewContext(outputText, { module: loaded, exports: loaded.exports });
const { ticketGroup, compareReportTickets, reportGroups } = loaded.exports;
const ordered = (tickets, edits) => [...tickets].sort((a, b) => compareReportTickets(a, b, edits)).map(t => t.key);

test("star overrides every status; removing it restores the source status group", () => {
  for (const [status, expected] of [["Pending", "pending"], ["Done", "done"], ["Testing", "active"], ["New", "new"], ["Open", "new"], [" 保留 ", "pending"]]) {
    const ticket = { key: status, status };
    assert.equal(ticketGroup(ticket, { pinned: true }), "confirm");
    assert.equal(ticketGroup(ticket, { pinned: false }), expected);
    assert.equal(ticket.status, status);
  }
});

test("Open and equivalent source statuses stay in Not started regardless of progress", () => {
  for (const status of ["Open", " OPEN ", "open", "New", "Not started", "未着手", "Chưa bắt đầu", "Chưa tiến hành"]) {
    assert.equal(ticketGroup({ status, percent: 85 }), "new");
  }
});

test("table order matches presentation groups, PM position, newly done and stable source order", () => {
  const tickets = ["Done", "New", "保留", "Testing", "Pending", "Closed", "In Progress", "Done"].map((status, i) => ({ key: String(i), status, newly_done: i === 7 }));
  const edits = { 0: { pinned: true, position: 2 }, 4: { pinned: true, position: 1 } };
  assert.deepEqual(Array.from(reportGroups), ["confirm", "active", "pending", "new", "done"]);
  assert.deepEqual(ordered(tickets, edits), ["4", "0", "3", "6", "2", "1", "7", "5"]);
  edits[0].pinned = edits[4].pinned = false;
  assert.deepEqual(ordered(tickets, edits), ["3", "6", "2", "4", "1", "7", "5", "0"]);
  assert.deepEqual(tickets.map(t => t.key), Array.from({ length: 8 }, (_, i) => String(i)));
});

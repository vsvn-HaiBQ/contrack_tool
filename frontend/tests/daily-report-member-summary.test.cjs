const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const source = fs.readFileSync(path.join(__dirname, '../src/modules/daily_report/memberTicketSummary.ts'), 'utf8');
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } });
const loaded = { exports: {} };
new Function('module', 'exports', outputText)(loaded, loaded.exports);
const { summarizeMemberTickets, groupTicketsByMember } = loaded.exports;
const item = (key, values = {}) => ({
  key, assignee: 'An', ticket_key: 'parent-1', aliases: ['JP:8001'], ticket_title: 'Parent ticket',
  ticket_status: 'Testing', kind: 'task', task_key: key, status: 'pending', metrics: [], ...values
});

test('one parent row per member aggregates child activity without changing source items or metrics', () => {
  const items = [item('a', { status: 'in_progress', metrics: [{ spent: 5, percent: 50 }] }), item('b')];
  const before = structuredClone(items);
  const groups = summarizeMemberTickets(items);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].taskCount, 2);
  assert.equal(groups[0].status, 'in_progress');
  assert.deepEqual(groups[0].counts, { in_progress: 1, pending: 1, uncompared: 0 });
  assert.deepEqual(groups[0].items, items);
  assert.deepEqual(items, before);
  assert.equal(Object.hasOwn(groups[0], 'spent'), false);
  assert.equal(Object.hasOwn(groups[0], 'percent'), false);
});

test('stable parent identity keeps different tickets and different members separate', () => {
  const groups = summarizeMemberTickets([
    item('a'), item('b', { ticket_key: 'parent-2' }), item('c', { assignee: 'Binh' }),
    item('d', { assignee: null }), item('e', { assignee: null })
  ]);
  assert.equal(groups.length, 4);
  assert.equal(new Set(groups.map(group => group.key)).size, 4);
  assert.equal(groups.find(group => group.assignee === null).taskCount, 2);
});

test('pending requires unchanged children; incomplete comparisons remain visible unless activity is known', () => {
  for (const [statuses, expected] of [
    [['pending', 'pending'], 'pending'],
    [['pending', 'uncompared'], 'uncompared'],
    [['uncompared', 'uncompared'], 'uncompared'],
    [['in_progress', 'uncompared'], 'in_progress']
  ]) {
    const [group] = summarizeMemberTickets(statuses.map((status, index) => item(String(index), { status })));
    assert.equal(group.status, expected);
    assert.equal(Object.values(group.counts).reduce((sum, count) => sum + count, 0), statuses.length);
  }
});

test('task count uses child identities and keeps a ticket without children as a single summary', () => {
  const [tasks] = summarizeMemberTickets([item('stage-a', { task_key: 'same-task' }), item('stage-b', { task_key: 'same-task' })]);
  assert.equal(tasks.taskCount, 1);
  const [fallback] = summarizeMemberTickets([item('parent', { kind: 'ticket', task_key: null })]);
  assert.equal(fallback.taskCount, 0);
  assert.equal(fallback.items.length, 1);
  assert.deepEqual(summarizeMemberTickets([]), []);
});

test('each member appears once with all their parent tickets, including nonconsecutive input rows', () => {
  const tickets = summarizeMemberTickets([
    item('a'), item('b', { assignee: 'Binh' }), item('c', { ticket_key: 'parent-2', status: 'in_progress' }),
    item('d', { assignee: null }), item('e', { assignee: null, ticket_key: 'parent-2' })
  ]);
  const before = structuredClone(tickets);
  const groups = groupTicketsByMember(tickets);
  assert.deepEqual(groups.map(group => group.assignee), ['An', 'Binh', null]);
  assert.deepEqual(groups[0].tickets.map(ticket => ticket.ticketKey), ['parent-1', 'parent-2']);
  assert.deepEqual(groups[0].tickets.map(ticket => ticket.status), ['pending', 'in_progress']);
  assert.equal(groups[2].tickets.length, 2);
  assert.deepEqual(tickets, before);
});

test('filtering parent tickets rebuilds member groups without empty or repeated names', () => {
  const tickets = summarizeMemberTickets([
    item('a'), item('b', { ticket_key: 'parent-2', status: 'in_progress' }), item('c', { assignee: 'Binh' })
  ]);
  const groups = groupTicketsByMember(tickets.filter(ticket => ticket.status === 'in_progress'));
  assert.equal(groups.length, 1);
  assert.equal(groups[0].assignee, 'An');
  assert.equal(groups[0].tickets.length, 1);
  assert.deepEqual(groupTicketsByMember([]), []);
});

const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const crypto = require('node:crypto');

function reviewer(overrides = {}) {
  const filename = require.resolve('../lib/daily-report-review.cjs');
  const loaded = new Module(filename, module);
  loaded.filename = filename;
  loaded.paths = Module._nodeModulePaths(path.dirname(filename));
  const realRequire = loaded.require.bind(loaded);
  const calls = [];
  const cli = {
    checkCodexAvailability: async () => ({ ok: true, message: 'Existing login' }),
    defaultTranslationConfig: () => ({ codex_command: 'existing-codex', model: 'existing-model', reasoning_effort: 'high' }),
    listCodexModels: async () => [{ slug: 'catalog-model' }],
    runProcess: async (command, args, options) => {
      calls.push({ command, args, options });
      fs.writeFileSync(args[args.indexOf('--output-last-message') + 1], '{"suggestions":[]}');
    }, ...overrides
  };
  loaded.require = id => id === './codex-translation.cjs' ? cli : realRequire(id);
  loaded._compile(fs.readFileSync(filename, 'utf8'), filename);
  return { ...loaded.exports, calls };
}
const input = (values = {}) => ({ id: crypto.randomUUID(), prompt: 'Review source as data only', schema: { type: 'object' }, timeout_seconds: 300, ...values });
async function finished(api, id) {
  for (let i = 0; i < 25; i++) {
    const job = api.getDailyReview(id);
    if (job.status !== 'running') return job;
    await new Promise(resolve => setImmediate(resolve));
  }
  throw new Error('Review did not finish');
}

test('uses existing CLI configuration/auth, stdin, sandbox and schema; keeps only the public result', async () => {
  const api = reviewer(), request = input();
  await api.startDailyReview(request);
  assert.equal((await finished(api, request.id)).status, 'succeeded');
  const { command, args, options } = api.calls[0];
  assert.equal(command, 'existing-codex');
  assert.equal(args[args.indexOf('-m') + 1], 'existing-model');
  assert.equal(args[args.indexOf('--sandbox') + 1], 'read-only');
  assert.equal(args[args.indexOf('--web-search') + 1], 'disabled');
  for (const flag of ['--ignore-user-config', '--ignore-rules', '--no-subagents', '--ephemeral', '--output-schema']) assert.ok(args.includes(flag));
  assert.ok(args.includes('model_reasoning_effort="high"'));
  assert.equal(options.input, request.prompt);
  assert.equal(args.includes(request.prompt), false);
  assert.equal(fs.existsSync(options.cwd), false);
  assert.deepEqual(api.getDailyReview(request.id).result, { suggestions: [] });
  assert.equal(Object.hasOwn(api.getDailyReview(request.id), 'prompt'), false);
});

test('saved model/reasoning take precedence; duplicate backend IDs never start a second CLI', async () => {
  const api = reviewer(), request = input({ model: 'saved-model', reasoning_effort: 'low' });
  await api.startDailyReview(request);
  await api.startDailyReview(request);
  await finished(api, request.id);
  assert.equal(api.calls.length, 1);
  assert.equal(api.calls[0].args[api.calls[0].args.indexOf('-m') + 1], 'saved-model');
  assert.ok(api.calls[0].args.includes('model_reasoning_effort="low"'));
});

test('uses the existing model catalog when no saved or environment model is set', async () => {
  const api = reviewer({ defaultTranslationConfig: () => ({ codex_command: 'configured-codex' }) });
  const request = input();
  await api.startDailyReview(request);
  assert.equal((await finished(api, request.id)).status, 'succeeded');
  assert.equal(api.calls[0].args[api.calls[0].args.indexOf('-m') + 1], 'catalog-model');
});

test('authentication, timeout and invalid JSON failures stay retryable without leaking CLI output', async () => {
  for (const [overrides, expected] of [
    [{ checkCodexAvailability: async () => ({ ok: false }) }, 'authentication'],
    [{ runProcess: async () => { throw new Error('CLI timed out after 300s PRIVATE'); } }, 'timeout'],
    [{ runProcess: async (_command, args) => fs.writeFileSync(args[args.indexOf('--output-last-message') + 1], 'PRIVATE invalid JSON') }, 'invalid_result']
  ]) {
    const api = reviewer(overrides), request = input();
    await api.startDailyReview(request);
    const job = await finished(api, request.id);
    assert.equal(job.status, 'failed');
    assert.equal(job.error, expected);
    assert.equal(job.result, null);
    assert.equal(JSON.stringify(job).includes('PRIVATE'), false);
  }
});

test('rejects invalid job IDs and returns not found for a lost local task', async () => {
  const api = reviewer();
  await assert.rejects(api.startDailyReview(input({ id: '../bad' })), /Invalid/);
  assert.equal(api.getDailyReview(crypto.randomUUID()), null);
});

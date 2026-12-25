const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

function load({ origin = "http://10.166.136.7:8888", config = {}, env = {} } = {}) {
  const source = fs.readFileSync(path.join(__dirname, "../src/shared/runtimeConfig.ts"), "utf8").replaceAll("import.meta.env", "testEnv");
  const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } });
  const module = { exports: {} };
  vm.runInNewContext(outputText, { module, exports: module.exports, URL, testEnv: env,
    window: { CONTRACK_CONFIG: config, location: { origin, hostname: new URL(origin).hostname } } });
  return module.exports;
}

test("shared Box callback uses its configured HTTPS origin while the web is on a LAN HTTP URL", () => {
  const config = load({ config: { boxRedirectBase: "https://contrack.example.test/" } });
  assert.equal(config.boxOAuthRedirectUri, "https://contrack.example.test/api/box/oauth/callback");
});

test("existing Box auth keeps its loopback callback for the LAN HTTP deployment", () => {
  const config = load();
  assert.equal(config.boxOAuthRedirectUri, "http://127.0.0.1:3219/box/oauth/callback");
  assert.equal(config.apiBackendBase, "http://10.166.136.7:8888");
});

test("Box callback honors runtime config before build env and preserves the API path", () => {
  const options = { config: { apiBase: "/service/api", boxRedirectBase: "https://runtime.example.test" }, env: { VITE_BOX_REDIRECT_BASE: "https://build.example.test" } };
  assert.equal(load(options).boxOAuthRedirectUri, "https://runtime.example.test/service/api/box/oauth/callback");
  assert.equal(load({ env: options.env }).boxOAuthRedirectUri, "https://build.example.test/api/box/oauth/callback");
});

function connection(runtime) {
  const calls = [];
  const source = fs.readFileSync(path.join(__dirname, '../src/modules/box/connection.ts'), 'utf8');
  const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2021 } });
  const module = { exports: {} };
  const mocks = {
    './api': { boxApi: { startOAuth: async payload => { calls.push(['oauth', payload]); return { authorize_url: 'fixture-url' }; } } },
    '../../shared/localServer': { localServerBase: 'http://127.0.0.1:3219', localServerApi: { setSetting: async (key, value) => calls.push([key, value]) } },
    '../../shared/runtimeConfig': runtime
  };
  new Function('require', 'module', 'exports', outputText)(id => { assert.ok(mocks[id], id); return mocks[id]; }, module, module.exports);
  return { ...module.exports, calls };
}

test('shared Box auth prepares the existing local callback proxy for the current backend', async () => {
  const client = connection(load());
  await client.startBoxAuthorization();
  assert.deepEqual(client.calls, [
    ['box.oauth.backend_base', 'http://10.166.136.7:8888'],
    ['box.oauth.callback_path', '/api/box/oauth/callback'],
    ['oauth', { redirect_uri: 'http://127.0.0.1:3219/box/oauth/callback' }]
  ]);
});

test('shared Box auth skips local proxy settings when the tool already has an HTTPS callback', async () => {
  const client = connection(load({ config: { boxRedirectBase: 'https://contrack.example.test' } }));
  await client.startBoxAuthorization();
  assert.deepEqual(client.calls, [['oauth', { redirect_uri: 'https://contrack.example.test/api/box/oauth/callback' }]]);
});

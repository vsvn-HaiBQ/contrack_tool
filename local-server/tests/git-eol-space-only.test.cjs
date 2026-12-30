const assert = require("node:assert/strict");
const { test } = require("node:test");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { fixWorkingTree, previewWorkingTree, structuredDiff } = require("../lib/git-eol-local.cjs");

function git(repo, ...args) {
  const result = spawnSync("git", args, { cwd: repo, encoding: "utf8" });
  assert.equal(result.status, 0, result.stderr || result.error?.message);
}

test("local preview and fix recognize edits on whitespace-only lines", (t) => {
  const repo = fs.mkdtempSync(path.join(os.tmpdir(), "ct-eol-local-test-"));
  t.after(() => {
    const tempRoot = path.resolve(os.tmpdir());
    const target = path.resolve(repo);
    assert.ok(target.startsWith(tempRoot + path.sep));
    fs.rmSync(target, { recursive: true, force: true });
  });

  git(repo, "init", "-q");
  git(repo, "config", "user.name", "Test User");
  git(repo, "config", "user.email", "test@example.com");
  git(repo, "config", "core.autocrlf", "false");

  const cases = [
    { name: "space-to-tab.txt", base: " \n", source: "\t\n" },
    { name: "tab-to-space.txt", base: "\t\n", source: " \n" },
    { name: "added-tab.txt", base: " \n", source: " \t\n" },
    { name: "added-space.txt", base: "\t\n", source: "\t \n" },
    { name: "empty-to-space.txt", base: "\n", source: " \n" },
    { name: "repeated-lines.txt", base: " \n \ncode\n", source: "\t\n \ncode\n" },
  ];
  for (const item of cases) {
    fs.writeFileSync(path.join(repo, item.name), item.base);
  }
  fs.writeFileSync(path.join(repo, "internal-change.txt"), "left right\n");
  git(repo, "add", "--all");
  git(repo, "commit", "-qm", "base");

  for (const item of cases) {
    fs.writeFileSync(path.join(repo, item.name), item.source);
  }
  fs.writeFileSync(path.join(repo, "internal-change.txt"), "left\tright\n");

  const preview = previewWorkingTree({ sourceFolder: repo });
  assert.deepEqual(preview.files.map((file) => file.path).sort(), cases.map((item) => item.name).sort());
  for (const file of preview.files) {
    assert.equal(file.space_only_lines, 1, file.path);
    const diff = structuredDiff({ sessionId: preview.session_id, path: file.path });
    assert.equal(diff.stats.space_only, 1, file.path);
    assert.ok(diff.rows.some((row) => row.type === "replace"), file.path);
  }

  const fixed = fixWorkingTree({
    sessionId: preview.session_id,
    files: preview.files.map((file) => file.path),
    fixSpaceOnly: true,
  });
  assert.equal(fixed.total_restored_space_only_lines, cases.length);
  assert.equal(fixed.failed_files.length, 0);
  for (const item of cases) {
    assert.equal(fs.readFileSync(path.join(repo, item.name), "utf8"), item.base, item.name);
  }
  assert.equal(fs.readFileSync(path.join(repo, "internal-change.txt"), "utf8"), "left\tright\n");
});

const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { checkCodexAvailability, defaultTranslationConfig, listCodexModels, runProcess } = require('./codex-translation.cjs');

const jobs = new Map();
const efforts = new Set(['minimal', 'low', 'medium', 'high', 'xhigh']);

async function dailyCodexHealth() {
  const codex = await checkCodexAvailability();
  return { ok: codex.ok, message: codex.message };
}

function publicJob(job) {
  return { id: job.id, status: job.status, result: job.result, error: job.error };
}

function getDailyReview(id) {
  const job = jobs.get(id);
  return job ? publicJob(job) : null;
}

async function startDailyReview(input) {
  const id = String(input?.id || '');
  if (!/^[a-f\d-]{36}$/i.test(id) || typeof input?.prompt !== 'string' || !input.prompt.trim() || !input.schema || typeof input.schema !== 'object') {
    throw Object.assign(new Error('Invalid Daily Report review input'), { statusCode: 400 });
  }
  if (jobs.has(id)) return publicJob(jobs.get(id));
  for (const [key, job] of jobs) {
    if (job.finishedAt && Date.now() - job.finishedAt > 60 * 60 * 1000) jobs.delete(key);
  }
  if (jobs.size >= 50 || [...jobs.values()].filter(job => job.status === 'running').length >= 2) {
    throw Object.assign(new Error('Codex is busy. Retry after the current review finishes.'), { statusCode: 429 });
  }
  const job = { id, status: 'running', result: null, error: null, finishedAt: null };
  jobs.set(id, job);
  // Keep running in Node when the browser reloads; the same backend job ID resumes polling.
  void executeReview(job, input);
  return publicJob(job);
}

async function executeReview(job, input) {
  let work;
  try {
    const defaults = defaultTranslationConfig();
    const health = await dailyCodexHealth();
    if (!health.ok) {
      job.error = 'authentication';
      throw new Error('Codex is not authenticated');
    }
    const model = String(input.model || defaults.model || '').trim() || (await listCodexModels())[0]?.slug;
    if (!model) throw new Error('No Codex model available');
    const effort = String(input.reasoning_effort || defaults.reasoning_effort || '').trim();
    work = fs.mkdtempSync(path.join(os.tmpdir(), 'contrack-daily-review-'));
    const schema = path.join(work, 'schema.json');
    const output = path.join(work, 'result.json');
    fs.writeFileSync(schema, JSON.stringify(input.schema), 'utf8');
    const args = ['exec', '--sandbox', 'read-only', '--skip-git-repo-check', '--ephemeral',
      '--ignore-user-config', '--ignore-rules', '--web-search', 'disabled', '--no-subagents',
      '-m', model, '--output-schema', schema, '--output-last-message', output];
    if (efforts.has(effort)) args.push('-c', `model_reasoning_effort="${effort}"`);
    args.push('-');
    await runProcess(defaults.codex_command, args, {
      input: input.prompt, cwd: work,
      timeoutMs: Math.min(1800, Math.max(30, Number(input.timeout_seconds) || 300)) * 1000,
    });
    if (!fs.existsSync(output) || fs.statSync(output).size > 5 * 1024 * 1024) {
      job.error = 'invalid_result';
      throw new Error('Missing or oversized result');
    }
    try {
      job.result = JSON.parse(fs.readFileSync(output, 'utf8'));
      if (!Array.isArray(job.result?.suggestions)) throw new Error('Missing suggestions');
    } catch {
      job.error = 'invalid_result';
      throw new Error('Invalid JSON result');
    }
    job.status = 'succeeded';
  } catch (error) {
    job.status = 'failed';
    job.result = null;
    job.error ||= /timed out/i.test(error.message) ? 'timeout' : 'cli_failed';
  } finally {
    job.finishedAt = Date.now();
    if (work && path.dirname(path.resolve(work)) === path.resolve(os.tmpdir()) && path.basename(work).startsWith('contrack-daily-review-')) {
      try { fs.rmSync(work, { recursive: true, force: true }); } catch { /* A locked temporary file must not interrupt other jobs. */ }
    }
  }
}

module.exports = { dailyCodexHealth, getDailyReview, startDailyReview };

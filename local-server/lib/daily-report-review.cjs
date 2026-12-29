const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { checkCodexAvailability, defaultTranslationConfig, listCodexModels, runProcess } = require('./codex-translation.cjs');
const { getSetting } = require('./settings.cjs');

const jobs = new Map();
async function dailyCodexHealth(input = {}) {
  const codex = await checkCodexAvailability();
  if (!codex.ok) return { ok: false, error: 'authentication', message: codex.message };
  const defaults = defaultTranslationConfig();
  const models = await listCodexModels();
  const model = String(getSetting('daily_report.codex.model') || input.model || defaults.model || '').trim() || models[0]?.slug;
  const selected = models.find(item => item.slug === model);
  if (!selected) return { ok: false, error: 'model_unavailable', message: 'Selected model is not available to this Codex account.', model };
  const effort = String(getSetting('daily_report.codex.reasoning_effort') || input.reasoning_effort || defaults.reasoning_effort || selected.default_reasoning_level || '').trim();
  const levels = selected.supported_reasoning_levels || [];
  if (effort && levels.length && !levels.some(level => level.effort === effort)) {
    return { ok: false, error: 'reasoning_unsupported', message: 'Selected reasoning effort is not supported by this model.', model };
  }
  return { ok: true, message: codex.message, model, reasoning_effort: effort };
}

function cliErrorKind(error) {
  const text = String(error?.message || '');
  if (/timed out/i.test(text)) return 'timeout';
  if (/model[^\r\n]*(?:not supported|not available|does not exist|not found)|(?:unsupported|unknown|invalid)[^\r\n]*model/i.test(text)) return 'model_unavailable';
  if (/reasoning[^\r\n]*(?:not supported|unsupported|invalid)|(?:unsupported|invalid)[^\r\n]*reasoning/i.test(text)) return 'reasoning_unsupported';
  if (/context[_ ](?:length|window)|maximum context|too many tokens|input[^\r\n]*too (?:large|long)/i.test(text)) return 'input_too_large';
  return 'cli_failed';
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
    const health = await dailyCodexHealth(input);
    if (!health.ok) {
      job.error = health.error;
      throw new Error(health.message);
    }
    const model = health.model;
    const effort = health.reasoning_effort;
    work = fs.mkdtempSync(path.join(os.tmpdir(), 'contrack-daily-review-'));
    const schema = path.join(work, 'schema.json');
    const output = path.join(work, 'result.json');
    fs.writeFileSync(schema, JSON.stringify(input.schema), 'utf8');
    const args = ['exec', '--sandbox', 'read-only', '--skip-git-repo-check', '--ephemeral',
      '--ignore-user-config', '--ignore-rules', '--web-search', 'disabled', '--no-subagents',
      '-m', model, '--output-schema', schema, '--output-last-message', output];
    if (/^[a-z_]+$/.test(effort)) args.push('-c', `model_reasoning_effort="${effort}"`);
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
    job.error ||= cliErrorKind(error);
  } finally {
    job.finishedAt = Date.now();
    if (work && path.dirname(path.resolve(work)) === path.resolve(os.tmpdir()) && path.basename(work).startsWith('contrack-daily-review-')) {
      try { fs.rmSync(work, { recursive: true, force: true }); } catch { /* A locked temporary file must not interrupt other jobs. */ }
    }
  }
}

module.exports = { dailyCodexHealth, getDailyReview, startDailyReview };

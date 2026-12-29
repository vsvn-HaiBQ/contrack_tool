// Invented CLI for the browser integration test. Never contacts a model provider.
const fs = require('node:fs');
const args = process.argv.slice(2);
const mode = () => fs.readFileSync(process.env.CONTRACK_TEST_CODEX_MODE_FILE, 'utf8').trim();
if (args[0] === '--version') console.log('codex-cli fixture');
else if (args[0] === 'login' && args[1] === 'status') {
  console.log(mode() === 'auth' ? 'Not logged in' : 'Using existing fixture auth');
  process.exitCode = mode() === 'auth' ? 1 : 0;
} else if (args[0] === 'debug' && args[1] === 'models') console.log(JSON.stringify({ models: ['catalog-fixture-model', 'saved-fixture-model'].map(slug => ({ slug, supported_reasoning_levels: [{ effort: 'low' }, { effort: 'medium' }] })) }));
else if (args[0] === 'exec') {
  let prompt = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', chunk => { prompt += chunk; });
  process.stdin.on('end', () => {
    const payload = JSON.parse(prompt.slice(prompt.lastIndexOf('\n') + 1));
    const ticket = payload.draft.tickets[0];
    const output = args[args.indexOf('--output-last-message') + 1];
    const result = { suggestions: [{ ticket_key: ticket.key, ticket_codes: ticket.aliases, recommend_pin: true,
      reason: 'Fixture review', evidence: ['Estimate!2'], verify: ['Confirm fixture'],
      summary_vi: 'Fixture VI review', summary_jp: 'Fixture JP review', next_step: 'Confirm' }] };
    fs.appendFileSync(process.env.CONTRACK_TEST_CODEX_CALLS_FILE, JSON.stringify({ model: args[args.indexOf('-m') + 1], args, codex_home: process.env.CODEX_HOME }) + '\n');
    setTimeout(() => fs.writeFileSync(output, mode() === 'invalid' ? 'PRIVATE invalid JSON' : JSON.stringify(result)), 1500);
  });
} else process.exitCode = 2;

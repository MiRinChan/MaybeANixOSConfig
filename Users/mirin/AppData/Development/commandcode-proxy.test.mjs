// Run with the patched module's definitions, before it starts listening.
import assert from 'node:assert/strict';

function fixture({ branch = 'main', root = '/work', first = 'hello', extra = [] } = {}) {
  const text = [
    'Stable instructions.\n', '<fx-turn-context>', 'fx_version: 0.0.20',
    'workspace_root: ' + root, 'current_directory: ' + root + '/pkg',
    'operating_system: Linux 7', 'git_branch: ' + branch, 'git_worktree: dirty',
    '</fx-turn-context>', 'Keep this suffix.',
  ].join('\n');
  const chat = convertResponsesToChat({
    model: 'mock', prompt_cache_key: 'shared-prefix',
    input: [{ role: 'system', content: text }, { role: 'user', content: first }, ...extra],
    tools: [{ type: 'function', name: 'read_file' }, { type: 'function', name: 'shell' }],
  });
  assert.equal(chat.prompt_cache_key, 'shared-prefix');
  const body = buildCcRequest(chat);
  applyFxContext(body);
  assert.equal(body.params.system.map(b => b.text).join(''), text);
  assert.deepEqual(body.params.system.map(b => b.cache_control), [{ type: 'ephemeral' }, undefined]);
  assert.deepEqual(body.params.tools.map(t => t.name), ['read_file', 'shell']);
  assert.equal(body.config.workingDir, root + '/pkg');
  assert.equal(body.config.environment, 'linux');
  assert.equal(body.config.currentBranch, branch);
  assert.equal(body.config.gitStatus, 'dirty');
  assert.equal(body.config.isGitRepo, true);
  return body;
}

const initial = fixture();
const next = fixture({ branch: 'next', extra: [
  { role: 'assistant', content: 'OK' }, { role: 'user', content: 'continue' },
] });
const session = body => getSessionId({}, 'test', 'shared-prefix', body);
assert.equal(session(initial), session(next));
assert.notEqual(session(initial), session(fixture({ root: '/other' })));
assert.notEqual(session(initial), session(fixture({ first: 'different' })));
assert.deepEqual(next.params.messages.slice(0, 1), initial.params.messages);
assert.equal(next.params.messages.length, 3);
const uuid = '40000000-0000-4000-8000-000000000001';
assert.equal(getSessionId({}, 'test', uuid, initial), uuid);
assert.equal(getSessionId({ 'x-session-id': 'explicit-session' }, 'test', uuid, next), 'explicit-session');

const plain = buildCcRequest(convertResponsesToChat({
  instructions: 'plain', input: initial.params.system.map(b => b.text).join(''), model: 'mock',
}));
const before = JSON.stringify(plain);
applyFxContext(plain);
assert.equal(JSON.stringify(plain), before);
const usage = { inputTokens: 100, outputTokens: 2, inputTokenDetails: { cacheReadTokens: 80, cacheWriteTokens: 10 } };
assert.deepEqual(buildResponsesUsage(usage).input_tokens_details, { cached_tokens: 80, cache_write_tokens: 10 });
assert.equal(buildResponsesUsage({ ...usage, cachedInputTokens: 0 }).input_tokens_details.cached_tokens, 0);
process.exit(0);

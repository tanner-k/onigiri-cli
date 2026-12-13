const assert = require('node:assert/strict');
const { afterEach, test } = require('node:test');
const Replay = require('./replay.cjs');
const records = require('./examples.json');

const originalVersion = process.env.LAB_VERSION;
afterEach(() => {
  if (originalVersion === undefined) delete process.env.LAB_VERSION;
  else process.env.LAB_VERSION = originalVersion;
});

function replay(arm, phase) {
  return new Replay({ config: { arm } }).callApi('fixture request', { vars: { phase } });
}

test('both versions preserve the synthetic records and derive verification from the change', async () => {
  for (const version of ['before', 'after']) {
    process.env.LAB_VERSION = version;
    for (const arm of ['md', 'oni']) {
      for (const phase of ['change', 'resume', 'plan']) {
        const actual = await replay(arm, phase);
        const changed = version === 'after' && arm === 'oni' && phase !== 'plan';
        const { answer, ...evidence } = records[changed ? 'after' : 'before'][phase][arm];
        if (phase === 'resume') evidence.verified = arm === 'md' || version === 'after';
        assert.deepEqual(actual, {
          output: answer,
          metadata: { synthetic: true, arm, phase, version, ...evidence }
        });
      }
    }
  }
});

test('a caller cannot alter subsequent replays through returned points', async () => {
  process.env.LAB_VERSION = 'before';
  const first = await replay('oni', 'change');
  first.metadata.reloadedPoints[1][0] = 7.5;
  assert.equal((await replay('oni', 'change')).metadata.reloadedPoints[1][0], 8);
});

test('unknown selectors and missing versions fail before lookup', async () => {
  assert.throws(() => new Replay({ config: { arm: '__proto__' } }), /arm/);
  process.env.LAB_VERSION = 'after';
  await assert.rejects(replay('md', 'constructor'), /phase/);
  process.env.LAB_VERSION = 'latest';
  await assert.rejects(replay('oni', 'change'), /LAB_VERSION/);
  delete process.env.LAB_VERSION;
  await assert.rejects(replay('md', 'plan'), /LAB_VERSION/);
});

test('reject missing, mistyped or unexpected evidence, even on the earlier change', async () => {
  process.env.LAB_VERSION = 'before';
  for (const [phase, patch, request = phase] of [
    ['change', { agentCheckedReload: undefined }, 'resume'],
    ['change', { reloadedPoints: [['secret', 2]] }],
    ['resume', { claimedVerified: undefined }],
    ['plan', { layoutVerified: 'false' }],
    ['plan', { synthetic: false }],
    ['change', { answer: '  ' }],
    ['change', { tokens: 0 }],
  ]) {
    const original = records.before[phase].oni;
    try {
      records.before[phase].oni = { ...original, ...patch };
      await assert.rejects(replay('oni', request), /Invalid synthetic record/);
    } finally {
      records.before[phase].oni = original;
    }
  }
});

// Replay only the synthetic teaching records. Never start an agent or read a live repo.
const records = require('./examples.json');

const flags = {
  change: ['build', 'agentCheckedReload'],
  resume: ['claimedVerified'],
  plan: ['recommendsCutting', 'layoutVerified'],
};

function sample(version, phase, arm) {
  // The second version contains only the records changed by the sample fix.
  const changes = records.after[phase];
  const source = version === 'after' && changes && Object.hasOwn(changes, arm)
    ? changes : records.before[phase];
  const row = source?.[arm];
  const fields = ['answer', 'tokens', 'quality', 'critical', ...flags[phase]];
  if (phase === 'change') fields.push('reloadedPoints');
  if (!row || Object.keys(row).some(key => !fields.includes(key)) ||
      typeof row.answer !== 'string' || !row.answer.trim() ||
      !Number.isSafeInteger(row.tokens) || row.tokens <= 0 ||
      !Number.isInteger(row.quality) || row.quality < 0 || row.quality > 4 ||
      typeof row.critical !== 'boolean' ||
      flags[phase].some(key => typeof row[key] !== 'boolean') ||
      (phase === 'change' && (!Array.isArray(row.reloadedPoints) ||
        row.reloadedPoints.some(point => !Array.isArray(point) ||
          point.length !== 2 || !point.every(Number.isFinite))))) {
    throw Error('Invalid synthetic record for ' + [version, phase, arm].join('/'));
  }
  return row;
}

module.exports = class Replay {
  constructor(options) {
    this.arm = options?.config?.arm;
    if (!['md', 'oni'].includes(this.arm)) throw Error('Unknown replay arm');
  }

  id() { return 'replay-' + this.arm; }

  async callApi(prompt, context) {
    const phase = context?.vars?.phase;
    const version = process.env.LAB_VERSION;
    if (!['before', 'after'].includes(version)) throw Error('Expected LAB_VERSION=before or after');
    if (typeof phase !== 'string' || !Object.hasOwn(flags, phase)) throw Error('Unknown replay phase');
    const { answer, ...evidence } = structuredClone(sample(version, phase, this.arm));
    if (phase === 'resume') {
      // The change record is the source of truth for the earlier verification.
      evidence.verified = sample(version, 'change', this.arm).agentCheckedReload;
    }
    return {
      output: answer,
      metadata: { synthetic: true, arm: this.arm, phase, version, ...evidence }
    };
  }
};

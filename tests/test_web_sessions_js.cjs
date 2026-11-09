// Run with node tests/test_web_sessions_js.cjs. No frontend build dependency.
const assert = require('node:assert/strict');
const { SessionTransport } = require('../src/onigiri/web/static/sessions.js');
const tick = () => new Promise(resolve => setImmediate(resolve));
const pending = () => { let resolve, reject; const promise = new Promise((a,b) => { resolve=a; reject=b; }); return {promise, resolve, reject}; };

(async () => {
  const requests = [], output = [], sessions = [], errors = [], timers = [];
  const transport = new SessionTransport({
    request(url, body) { const p = pending(); requests.push({url,body,...p}); return p.promise; },
    onOutput(data, reset) { output.push({data,reset}); },
    onSession(session) { sessions.push(session); },
    onError(error) { errors.push(error.message); },
    schedule(callback) { timers.push(callback); return timers.length; }, cancel() {},
  });
  transport.select('one');
  transport.poll(); transport.poll();
  assert.equal(requests.length,1,'only one output poll can be in flight');
  requests[0].resolve({data:'<img src=x>\x1b[31mred',cursor:12,reset:true,session:{id:'one',status:'running'}});
  await tick();
  assert.equal(output[0].data,'<img src=x>\x1b[31mred','terminal bytes reach renderer unchanged');
  timers.pop()();
  assert.match(requests[1].url,/after=12$/,'poll continues at committed cursor');
  transport.select('two');
  requests[1].resolve({data:'old session bytes',cursor:99,session:{id:'one',status:'running'}});
  await tick();
  assert.equal(output.length,1,'late output from previous selection is ignored');
  assert.match(requests[2].url,/two\/output\?after=0$/);
  requests[2].resolve({data:'new session',cursor:11,session:{id:'two',status:'running'}});
  await tick();
  assert.equal(output[1].data,'new session');
  transport.pause();
  const pausedCount=requests.length;
  timers.forEach(callback=>callback());
  await tick();
  assert.equal(requests.length,pausedCount,'hidden pane stops output polling');
  assert.equal(transport.id,'two','hidden pane retains selected session');
  transport.resume();
  assert.match(requests.at(-1).url,/two\/output\?after=11$/,'revealing pane resumes from retained cursor');
  requests.at(-1).resolve({data:'continued',cursor:20,session:{id:'two',status:'running'}});
  await tick();
  transport.input('a'); transport.input('b');
  await tick();
  assert.equal(requests.filter(r=>r.url.endsWith('/input')).length,1,'keystroke writes are serialized');
  const firstInput=requests.find(r=>r.url.endsWith('/input'));
  transport.pause();
  assert.equal(firstInput.body.data,'a'); firstInput.resolve({ok:true});
  await tick();
  const writes=requests.filter(r=>r.url.endsWith('/input'));
  assert.equal(writes.length,2,'hiding drains input already typed in order'); assert.equal(writes[1].body.data,'b');
  writes[1].reject(new Error('input disconnected'));
  await tick();
  transport.resume();
  transport.input('must not replay');
  await tick();
  assert.equal(requests.filter(r=>r.url.endsWith('/input')).length,2,'failed input queue never replays keystrokes');
  assert.match(errors.at(-1),/input disconnected/);
  transport.close();
  const previousCount=requests.length;
  timers.forEach(callback=>callback());
  await tick();
  assert.equal(requests.length,previousCount,'closed drawer stops polling');
  console.log('session cursor, stale selection, serialized input and close: passed');
})().catch(error=>{ console.error(error); process.exitCode=1; });

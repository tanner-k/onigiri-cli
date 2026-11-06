// Browser controller regressions without a DOM package or frontend build.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const tick = () => new Promise(resolve => setImmediate(resolve));
const callbacks = [], timers = [], requests = [];
const nodes = new Map();
function element(id) {
  if (!nodes.has(id)) nodes.set(id, {
    id, hidden: true, value: '', textContent: '', disabled: false, options: [], style: {}, getBoundingClientRect() { return {height:400}; }, classList: {toggle() {}},
    events: {}, addEventListener(name, fn) { this.events[name] = fn; },
    replaceChildren(...children) { this.options = children; }, add(option) { this.options.push(option); },
    querySelector() { return element('focus-submit'); }, focus() {},
  });
  return nodes.get(id);
}
const session = {id:'one',item_key:'DEMO',item_title:'Product',provider:'claude',cwd:'/tmp',status:'running',task_key:null};
const window = {
  document: {
    getElementById(id) { return id === 'sessions-page' ? null : element(id); },
    addEventListener(name,callback) { callbacks.push(callback); }, body:{style:{},classList:{toggle(){}}},
  }, addEventListener() {},
  Terminal: class { constructor() { this.options={};this.cols=80;this.rows=24; } loadAddon(){} open(){} onData(fn){this.input=fn;} onTitleChange(){} focus(){} dispose(){} reset(){} write(){} },
  FitAddon:{FitAddon:class{fit(){}}},
};
const context = {
  window, document:window.document, console,
  localStorage:{getItem(){return JSON.stringify({id:'one',open:true});},setItem(){}},
  Option:class{constructor(text,value){this.textContent=text;this.value=value;}},
  setTimeout(callback) { assert.equal(this,undefined,'native timers must be called without the transport as receiver'); timers.push(callback);return timers.length; },
  clearTimeout() { assert.equal(this,undefined,'native timer cancellation must not bind a transport receiver'); },
  fetch:async(url,options)=>{
    requests.push({url,options});
    let data = url.includes('/options?') ? {items:[{key:'DEMO-3',kind:'task',title:'Focus task'}]} : url.includes('/output?') ? {data:'ready',cursor:5,session:{...session}} : {...session};
    if(url.endsWith('/focus')) { session.task_key=JSON.parse(options.body).task_key;data={...session}; }
    return {ok:true,status:200,json:async()=>data};
  },
};
vm.runInNewContext(fs.readFileSync('src/onigiri/web/static/sessions.js','utf8'),context);
(async()=>{
  callbacks.forEach(fn=>fn());await tick();await tick();
  assert.equal(element('terminal-status').textContent,'running','saved session reattaches');
  element('terminal-task').value='DEMO-3';
  element('terminal-task').events.change?.();
  assert.ok(timers.length,'output poll schedules its next read');
  timers.pop()();await tick();
  assert.equal(element('terminal-task').value,'DEMO-3','output poll preserves an unsaved task selection');
  await element('terminal-focus').events.submit({preventDefault(){},target:element('terminal-focus')});
  assert.equal(session.task_key,'DEMO-3','Set focus saves the selected task');
  assert.match(element('terminal-message').textContent,/focus saved/i);
  const previousResize=requests.filter(request=>request.url.endsWith('/resize')).length;
  element('terminal-height').events.input({target:{value:'55'}});await tick();
  assert.equal(element('terminal-screen').style.height,'55vh','height control resizes the terminal container');
  assert.equal(requests.filter(request=>request.url.endsWith('/resize')).length,previousResize+1,'height control updates PTY size');
  console.log('browser timer receiver, navigation reattach, and unsaved task focus: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

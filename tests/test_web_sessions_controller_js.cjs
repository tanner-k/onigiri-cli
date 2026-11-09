// Workspace visibility and launch regressions without a frontend build dependency.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const tick = () => new Promise(resolve => setImmediate(resolve));
const events = {}, timers = new Map(), requests = [], identities = [], terminals = [];
let nextTimer = 0, fits = 0;
const nodes = new Map();
function element(id) {
  if (!nodes.has(id)) nodes.set(id, {
    id, hidden: false, value: '', textContent: '', disabled: false, options: [], style: {}, dataset: {},
    getBoundingClientRect(){return {height:400};}, classList: {toggle() {}}, events: {}, addEventListener(name, fn) { this.events[name] = fn; },
    replaceChildren(...children) { this.options = children; }, add(option) { this.options.push(option); },
    querySelector() { return element('focus-submit'); }, focus() {},
  });
  return nodes.get(id);
}
const session = {id:'one',item_key:'OLD-3',project_key:'CURRENT',item_title:'Product',provider:'claude',cwd:'/tmp',status:'running',task_key:null};
const window = {
  document: {
    hidden:false, body:{style:{},classList:{toggle(){}}}, getElementById(id) { return id === 'sessions-page' ? null : element(id); },
    addEventListener(name,callback) { (events[name] ||= []).push(callback); },
    querySelectorAll() { return []; },
  }, addEventListener(name,callback) { (events[name] ||= []).push(callback); },
  Terminal: class { constructor() { this.options={};this.cols=80;this.rows=24;this.output='';terminals.push(this); } loadAddon(){} open(){} onData(fn){this.input=fn;} focus(){} dispose(){this.disposed=true;} reset(){this.output='';} write(data){this.output+=data;} },
  FitAddon:{FitAddon:class{fit(){fits++;}}},
  OnigiriWorkspace: {
    show(tab) { element('workspace-pane').hidden=false;element('workspace-terminal').hidden=tab!=='terminal';emit('onigiri:item-selection',{key:'OTHER'});emit('onigiri:pane-visibility',{tab,visible:true}); },
    setTerminalIdentity(identity) { identities.push(identity); },
    projectColor(){return 0;},
  },
};
function emit(name, detail) { for (const callback of events[name] || []) callback({detail}); }
const context = {
  window, document:window.document, console,
  localStorage:{getItem(){return JSON.stringify({id:'one',open:true});},setItem(){}},
  Option:class{constructor(text,value){this.textContent=text;this.value=value;}},
  FormData:class{get(name){return {'item_key':element('session-attachment').value,'provider':'claude','cwd':element('session-cwd').value,'prompt':'Help plan'}[name];}},
  setTimeout(callback) { assert.equal(this,undefined); timers.set(++nextTimer,callback);return nextTimer; },
  clearTimeout(timer) { assert.equal(this,undefined); timers.delete(timer); },
  fetch:async(url,options)=>{
    requests.push({url,options});
    let data;
    if(url.includes('/options?')) { const scope=decodeURIComponent(url.split('scope=')[1]);data={items:[{key:scope,kind:'story',path:'OTHER/'+scope,title:'Other item',repo_path:'/tmp/other'},{key:'OLD-4',kind:'task',path:'CURRENT/OLD-4',title:'Focus task'}]}; }
    else if(url.endsWith('/capabilities')) data={providers:[{id:'claude',label:'Claude Code',available:true}]};
    else if(url.includes('/output?')) data={data:url.includes('after=0')?'ready':' next',cursor:5,session:{...session}};
    else if(url==='/api/sessions' && options.method==='POST') data={...session,id:'two',item_key:'OTHER',project_key:'OTHER'};
    else data={...session};
    if(url.endsWith('/focus')) { session.task_key=JSON.parse(options.body).task_key;data={...session}; }
    return {ok:true,status:200,json:async()=>data};
  },
};
vm.runInNewContext(fs.readFileSync('src/onigiri/web/static/sessions.js','utf8'),context);
(async()=>{
  emit('DOMContentLoaded');await tick();await tick();
  assert.equal(element('terminal-status').textContent,'running','saved session reattaches');
  assert.equal(identities.at(-1).project_key,'CURRENT','session identity comes from response ancestry, not key prefix');
  element('terminal-task').value='OLD-4';element('terminal-task').events.change();
  const timer=timers.entries().next().value;timers.delete(timer[0]);timer[1]();await tick();
  assert.equal(element('terminal-task').value,'OLD-4','output poll preserves unsaved task focus');
  const before=requests.length, created=terminals.length, beforeFits=fits;
  emit('onigiri:pane-visibility',{tab:'details',visible:true});
  for (const callback of [...timers.values()]) callback();await tick();
  assert.equal(requests.length,before,'Details tab suspends terminal output polling');
  assert.equal(terminals[0].disposed,undefined,'switching tabs retains the xterm instance');
  emit('onigiri:pane-visibility',{tab:'terminal',visible:false});
  emit('onigiri:pane-visibility',{tab:'terminal',visible:true});await tick();
  assert.equal(terminals.length,created,'revealing terminal reuses the same instance');
  assert.ok(requests.some(request=>request.url.endsWith('one/output?after=5')),'revealing terminal keeps its cursor');
  assert.ok(fits>beforeFits,'revealing terminal refits the PTY');
  assert.equal(element('terminal-task').value,'OLD-4','hiding terminal retains unsaved task focus');
  await element('terminal-focus').events.submit({preventDefault(){},target:element('terminal-focus')});
  assert.equal(session.task_key,'OLD-4');
  emit('pagehide');
  for (const callback of events.pageshow || []) callback({persisted:true});
  await tick();await tick();
  assert.equal(terminals.length,created+1,'restored browser history reconnects the same server session');
  assert.ok(!requests.some(request=>request.url.endsWith('/stop')||request.url.endsWith('/resume')||(request.url==='/api/sessions'&&request.options.method==='POST')),'visibility never changes process lifecycle');
  emit('onigiri:item-selection',{key:'OTHER'});await tick();
  assert.equal(identities.at(-1).project_key,'CURRENT','browsing Details does not recolor the selected agent');
  emit('onigiri:session-launch',{key:'OTHER'});await tick();await tick();
  assert.equal(element('session-attachment').value,'OTHER','scoped form works outside Sessions page');
  assert.equal(element('session-cwd').value,'/tmp/other');
  assert.equal(element('session-start').disabled,false);
  assert.ok(!requests.some(request=>request.url==='/api/sessions'&&request.options.method==='POST'),'opening launch form does not create a process');
  await element('session-launch').events.submit({preventDefault(){},target:element('session-launch')});
  const creates=requests.filter(request=>request.url==='/api/sessions'&&request.options.method==='POST');
  assert.equal(creates.length,1,'explicit Start launches exactly once');
  assert.equal(JSON.parse(creates[0].options.body).item_key,'OTHER');
  console.log('workspace session continuity, cursor, focus, identity, scoped launch and explicit Start: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

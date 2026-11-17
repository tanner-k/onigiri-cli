// Scope, lifecycle refresh and provider notices without frontend dependencies.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const callbacks=[],intervals=[],requests=[],nodes=new Map(),events={};
function element(id) {
  if(!nodes.has(id))nodes.set(id,{
    id,dataset:{},value:'',textContent:'',hidden:false,disabled:false,children:[],options:[],events:{},style:{},
    classList:{toggle(){}},addEventListener(name,fn){this.events[name]=fn;},
    replaceChildren(...children){this.children=children;this.options=children;},add(child){this.options.push(child);},
    append(...children){this.children.push(...children);},focus(){},
  });
  return nodes.get(id);
}
element('sessions-page').dataset.projects='["DEMO","OTHER"]';
element('sessions-page').dataset.scope='DEMO';
element('session-attachment').value='DEMO';
const window={document:{
  hidden:false,body:{style:{},classList:{toggle(){}}},getElementById:element,
  addEventListener(name,fn){if(name==='DOMContentLoaded')callbacks.push(fn);else(events[name]||=[]).push(fn);},querySelectorAll(){return[];},
  createElement(tag){return element(Symbol(tag));},
},addEventListener(){}};
let lifecycle='running', sessionProvider='codex';
const context={window,document:window.document,console,
  localStorage:{getItem(){return null;},setItem(){}},
  Option:class{constructor(text,value){this.textContent=text;this.value=value;}},
  setTimeout,clearTimeout,setInterval(callback){intervals.push(callback);return intervals.length;},clearInterval(){},
  fetch:async(url)=>{
    requests.push(url);let data;
    if(url.endsWith('/capabilities'))data={providers:[{id:'codex',label:'Codex',available:true,reason:'Using bundled CLI'}]};
    else if(url.includes('/options?')){const key=decodeURIComponent(url.split('scope=')[1]);data={items:[{key,kind:'project',path:key,title:'Product',repo_path:'/tmp/demo'}]};}
    else data={sessions:url.endsWith('scope=DEMO-3')?[]:[{id:'one',provider:sessionProvider,item_key:'DEMO',item_title:'Product',status:lifecycle,cwd:'/tmp/demo',can_resume:lifecycle!=='running'}]};
    return{ok:true,status:200,json:async()=>data};
  },
};
vm.runInNewContext(fs.readFileSync('src/onigiri/web/static/sessions.js','utf8'),context);
(async()=>{
  callbacks.forEach(fn=>fn());await tick();await tick();
  assert.ok(requests.includes('/api/sessions?scope=DEMO'));
  assert.ok(requests.includes('/api/sessions?scope=OTHER'));
  assert.ok(!requests.includes('/api/sessions'),'selected projects never request an unfiltered list');
  assert.equal(element('session-list').children.length,1,'duplicate sessions merge by durable identity');
  assert.match(element('session-provider-help').textContent,/Using bundled CLI/,'available provider compatibility notices are visible');
  assert.equal(element('session-start').disabled,false);
  for(const callback of events['onigiri:item-selection']||[])callback({detail:{key:'RESTORED'}});
  await tick();
  assert.equal(element('session-attachment').value,'DEMO','restored inspector cannot retarget the explicit Sessions URL launch scope');
  const initialCard=element('session-list').children[0];
  intervals[0]();await tick();
  assert.equal(element('session-list').children[0],initialCard,'unchanged polling preserves keyboard focus and DOM nodes');
  for(const callback of events['onigiri:center-refreshed']||[])callback({detail:{root:element('workspace-main')}});
  await tick();
  assert.notEqual(element('session-list').children[0],initialCard,'Details save forces a fresh Sessions list render without replacing its controls');
  const before=requests.length;window.document.hidden=true;intervals[0]();await tick();
  assert.equal(requests.length,before,'hidden pages skip background list refresh');
  window.document.hidden=false;lifecycle='stopped';sessionProvider='shell';intervals[0]();await tick();
  assert.match(element('session-list').children[0].children[1].textContent,/stopped/,'periodic refresh shows actual process lifecycle');
  assert.match(element('session-list').children[0].children[1].textContent,/Shell/);
  assert.ok(element('session-list').children[0].children.some(node=>node.textContent==='Open new shell'));
  assert.ok(!element('session-list').children[0].children.some(node=>node.textContent==='Resume conversation'));
  element('session-scope').value='DEMO-3';element('session-scope').events.change();await tick();
  assert.equal(requests.at(-1),'/api/sessions?scope=DEMO-3');
  assert.equal(element('session-list').children.length,0);
  assert.match(element('session-list-message').textContent,/No sessions/);
  console.log('project scopes, provider notices, lifecycle refresh and focus preservation: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

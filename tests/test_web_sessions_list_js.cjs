// Scope, lifecycle refresh and provider notices without frontend dependencies.
'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const callbacks=[],intervals=[],requests=[],nodes=new Map();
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
element('session-options').textContent=JSON.stringify([{key:'DEMO',repo_path:'/tmp/demo'},{key:'OTHER',repo_path:'/tmp/other'}]);
element('session-attachment').value='DEMO';
const window={document:{
  hidden:false,body:{style:{},classList:{toggle(){}}},getElementById:element,
  addEventListener(name,fn){if(name==='DOMContentLoaded')callbacks.push(fn);},querySelectorAll(){return[];},
  createElement(tag){return element(Symbol(tag));},
},addEventListener(){}};
let lifecycle='running';
const context={window,document:window.document,console,
  localStorage:{getItem(){return null;},setItem(){}},
  Option:class{constructor(text,value){this.textContent=text;this.value=value;}},
  setTimeout,clearTimeout,setInterval(callback){intervals.push(callback);return intervals.length;},clearInterval(){},
  fetch:async(url)=>{
    requests.push(url);let data;
    if(url.endsWith('/capabilities'))data={providers:[{id:'codex',label:'Codex',available:true,reason:'Using bundled CLI'}]};
    else data={sessions:url.endsWith('scope=DEMO-3')?[]:[{id:'one',provider:'codex',item_key:'DEMO',item_title:'Product',status:lifecycle,cwd:'/tmp/demo',can_resume:lifecycle!=='running'}]};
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
  const initialCard=element('session-list').children[0];
  intervals[0]();await tick();
  assert.equal(element('session-list').children[0],initialCard,'unchanged polling preserves keyboard focus and DOM nodes');
  const before=requests.length;window.document.hidden=true;intervals[0]();await tick();
  assert.equal(requests.length,before,'hidden pages skip background list refresh');
  window.document.hidden=false;lifecycle='stopped';intervals[0]();await tick();
  assert.match(element('session-list').children[0].children[1].textContent,/stopped/,'periodic refresh shows actual process lifecycle');
  element('session-scope').value='DEMO-3';element('session-scope').events.change();await tick();
  assert.equal(requests.at(-1),'/api/sessions?scope=DEMO-3');
  assert.equal(element('session-list').children.length,0);
  assert.match(element('session-list-message').textContent,/No sessions/);
  console.log('project scopes, provider notices, lifecycle refresh and focus preservation: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

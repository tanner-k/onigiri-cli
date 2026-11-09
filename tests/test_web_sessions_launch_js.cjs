// Global launch form: stale scope responses, identity, failures and explicit retries.
'use strict';
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm');
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const events={}, nodes=new Map(), requests=[], identities=[], delayed=new Map();
function element(id) {
  if(!nodes.has(id))nodes.set(id,{id,hidden:false,value:'',textContent:'',disabled:false,options:[],events:{},
    classList:{toggle(){}}, addEventListener(name,fn){this.events[name]=fn;},
    replaceChildren(...children){this.options=children;},add(option){this.options.push(option);},
  });
  return nodes.get(id);
}
function emit(name,detail){for(const callback of events[name]||[])callback({detail});}
let providerAvailable=true, createFails=true;
const window={document:{hidden:false,getElementById(id){return id==='sessions-page'?null:element(id);},addEventListener(name,fn){(events[name]||=[]).push(fn);}},
  addEventListener(){},OnigiriWorkspace:{
    show(tab){emit('onigiri:item-selection',{key:'BROWSED'});emit('onigiri:pane-visibility',{tab,visible:true});},
    setTerminalIdentity(value){identities.push(value);},
  },
};
const context={window,document:window.document,console,
  localStorage:{getItem(){return null;},setItem(){}},
  Option:class{constructor(text,value){this.textContent=text;this.value=value;}},
  FormData:class{get(name){return {item_key:element('session-attachment').value,provider:'codex',cwd:'/tmp',prompt:'Plan'}[name];}},
  setTimeout,clearTimeout,
  fetch:async(url,options)=>{
    requests.push({url,options});
    let data,ok=true;
    if(url.includes('/options?')){
      const key=decodeURIComponent(url.split('scope=')[1]);
      if(delayed.has(key))await new Promise(resolve=>delayed.set(key,resolve));
      data={items:[{key,title:'Moved item',kind:'story',path:'ACTUAL/'+key,repo_path:'/tmp/'+key}]};
    }else if(url.endsWith('/capabilities'))data={providers:[{id:'codex',label:'Codex',available:providerAvailable,reason:providerAvailable?'Using bundled CLI':'Missing provider'}]};
    else {ok=!createFails;data={error:'Launch connection lost'};}
    return {ok,status:ok?200:503,json:async()=>data};
  },
};
vm.runInNewContext(fs.readFileSync('src/onigiri/web/static/sessions.js','utf8'),context);
(async()=>{
  emit('DOMContentLoaded');
  delayed.set('SLOW',true);
  emit('onigiri:item-selection',{key:'SLOW'});
  emit('onigiri:item-selection',{key:'CURRENT'});await tick();
  delayed.get('SLOW')();await tick();
  assert.equal(element('session-attachment').value,'CURRENT','late options cannot retarget the launch form');
  assert.equal(element('session-cwd').value,'/tmp/CURRENT');
  assert.equal(identities.at(-1).project_key,'ACTUAL','unlaunched scope identity uses ancestry');
  emit('onigiri:item-selection',{key:null});await tick();
  assert.equal(element('terminal-launch').hidden,true,'clearing inspection hides an automatically scoped form');
  emit('onigiri:session-launch',{key:'EXPLICIT'});await tick();
  assert.equal(element('session-attachment').value,'EXPLICIT','showing Terminal cannot replace explicit launch attachment with browsed item');
  window.OnigiriWorkspace.show('terminal');await tick();
  assert.equal(element('session-attachment').value,'EXPLICIT','tab changes do not retarget an explicitly scoped form');
  assert.equal(element('session-start').disabled,false);
  const submit=()=>element('session-launch').events.submit({preventDefault(){},target:element('session-launch')});
  const first=submit();await submit();await first;
  assert.equal(requests.filter(request=>request.options.method==='POST').length,1,'pending Start prevents duplicate process creation');
  assert.match(element('session-launch-message').textContent,/Check saved sessions before retrying/);
  assert.equal(element('session-start').disabled,false,'failed launch permits an explicit retry');
  const count=requests.length;
  emit('onigiri:pane-visibility',{tab:'details',visible:true});
  emit('onigiri:pane-visibility',{tab:'terminal',visible:true});await tick();
  assert.equal(requests.length,count,'opening a pane does not retry failed launch');
  providerAvailable=false;
  emit('onigiri:session-launch',{key:'UNAVAILABLE'});await tick();
  assert.equal(element('session-start').disabled,true,'missing provider prevents launch');
  assert.match(element('session-launch-message').textContent,/Install Claude Code or Codex/);
  emit('onigiri:item-selection',{key:null});await tick();
  assert.equal(element('terminal-launch').hidden,false,'clearing inspection retains explicitly requested launch intent');
  console.log('launch scope races, ancestry, explicit Start, failure recovery and provider errors: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

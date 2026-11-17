'use strict';
// Exercise the browser adapter's URL and event handling with native Node APIs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const tick = () => new Promise(resolve => setImmediate(resolve));
class Node {
  constructor(id='') { this.id=id;this.hidden=false;this.dataset={};this.attrs={};this.listeners={};this.style={setProperty(){}};this.children=[];this.textContent='';this._html='';this.className='';this.scrollTop=0;this.scrollLeft=0;this.classList={values:new Set(),toggle:(key,on)=>on?this.classList.values.add(key):this.classList.values.delete(key),add:key=>this.classList.values.add(key),contains:key=>this.classList.values.has(key)}; }
  addEventListener(name,fn){(this.listeners[name]??=[]).push(fn);}
  removeEventListener(name,fn){this.listeners[name]=(this.listeners[name]||[]).filter(x=>x!==fn);}
  dispatchEvent(event){for(const fn of this.listeners[event.type]||[])fn(event);}
  setAttribute(key,value){this.attrs[key]=value;}
  removeAttribute(key){delete this.attrs[key];}
  hasAttribute(key){return key in this.attrs;}
  querySelector(selector){if(selector==='[role=tablist]')return tablist;if(selector==='.item-editor' && this._html==='editor')return editorForm;return null;}
  querySelectorAll(){return [];}
  replaceChildren(...nodes){this.children=nodes;this._html='';}
  append(...nodes){this.children.push(...nodes);}
  set innerHTML(html){this._html=html;}
  get innerHTML(){return this._html;}
  focus(){document.activeElement=this;}
  showModal(){this.open=true;}
  close(){this.open=false;}
}
const nodes=new Map();
const ids=['workspace-pane','workspace-main','workspace-detail-content','workspace-sidebar','workspace-divider','workspace-pane-toggle','workspace-sidebar-toggle','workspace-details-tab','workspace-message','workspace-leave-dialog','workspace-leave-description','workspace-details','workspace-expand','workspace-details-identity','workspace-outside','workspace-draft-indicator','workspace-close'];
ids.forEach(id=>nodes.set(id,new Node(id)));
const tablist=new Node('tablist'),editorForm=new Node('form');
const document=new Node('document');document.body=new Node('body');document.documentElement=new Node('html');document.activeElement=new Node('opener');
document.getElementById=id=>nodes.get(id)||null;document.createElement=tag=>new Node(tag);
const window=new Node('window');window.document=document;window.innerWidth=1440;
window.location={href:'http://127.0.0.1:8766/board?project=A&project=C',get origin(){return new URL(this.href).origin;},get pathname(){return new URL(this.href).pathname;},get search(){return new URL(this.href).search;},assign(url){this.href=url;}};
const history=[{url:window.location.href,state:null}];let at=0,pushes=0;
window.history={get state(){return history[at].state;},replaceState(state,_,url){history[at]={state,url:String(url)};window.location.href=String(url);},pushState(state,_,url){history.splice(++at);history.push({state,url:String(url)});window.location.href=String(url);pushes++;},go(offset){at+=offset;window.location.href=history[at].url;window.dispatchEvent({type:'popstate',state:history[at].state});}};
let dirty=false,pending=false;
const editor={isDirty:()=>dirty,isPending:()=>pending,save:async()=>{dirty=false;return true;}};
window.OnigiriItemEditor={init:()=>editor};
const fetches=[];let delayedResponse=null;
const context={window,document,URL,URLSearchParams,console,setTimeout,clearTimeout,queueMicrotask,
  CustomEvent:class {constructor(type,options){this.type=type;this.detail=options.detail;}},
  localStorage:{getItem(){return null;},setItem(){}},
  fetch:async url=>{fetches.push(url);if (url.includes('/slow')) return new Promise(resolve=>{delayedResponse=resolve;});const parsed=new URL(url,window.location.href);const key=decodeURIComponent(parsed.pathname.split('/').at(-1));return {ok:true,json:async()=>({key,project_key:key.split('-')[0],html:parsed.searchParams.has('edit')?'editor':'detail'})};},
};
vm.runInNewContext(fs.readFileSync('src/onigiri/web/static/workspace.js','utf8'),context);
document.dispatchEvent({type:'DOMContentLoaded'});
const workspace=window.OnigiriWorkspace;
async function choose(action){const dialog=nodes.get('workspace-leave-dialog');assert.equal(dialog.open,true,'dirty navigation asks before replacing');dialog.dispatchEvent({type:'click',target:{closest:()=>({dataset:{draftAction:action}})}});await tick();await tick();}
(async()=>{
  await workspace.inspect('A-1',{edit:true});
  assert.equal(new URL(window.location.href).searchParams.get('inspect'),'A-1');
  assert.deepEqual(new URL(window.location.href).searchParams.getAll('project'),['A','C']);
  dirty=true;
  const prevented={type:'beforeunload',preventDefault(){this.prevented=true;}};window.dispatchEvent(prevented);assert.equal(prevented.prevented,true);
  workspace.hide();workspace.show('details');
  assert.equal(dirty,true);assert.equal(fetches.length,1,'hide/reopen keeps the same form');
  const change=workspace.inspect('B-2',{edit:true});await tick();await choose('discard');await change;
  assert.equal(pushes,2);assert.equal(nodes.get('workspace-outside').hidden,false);
  window.history.go(-1);await tick();await choose('cancel');
  assert.equal(new URL(window.location.href).searchParams.get('inspect'),'B-2','cancelled Back restores the existing history entry');
  assert.equal(pushes,2,'cancelled Back must not add an entry');
  window.history.go(-1);await tick();await choose('discard');
  assert.equal(new URL(window.location.href).searchParams.get('inspect'),'A-1');
  assert.equal(pushes,2,'accepted Back must not push a new URL');
  window.history.go(1);await tick();await tick();
  assert.equal(new URL(window.location.href).searchParams.get('inspect'),'B-2');
  assert.equal(pushes,2);
  await workspace.inspect('C-3',{edit:true});dirty=true;
  window.history.go(-1);await tick();window.history.go(-1);await tick();await choose('cancel');
  assert.equal(new URL(window.location.href).searchParams.get('inspect'),'C-3','rapid Back cancellation restores the last committed selection once');
  const reload=workspace.requestLeave('reload');await tick();await choose('discard');assert.equal(await reload,true);
  window.dispatchEvent({type:'pageshow',persisted:true});
  const restoredWarning={type:'beforeunload',preventDefault(){this.prevented=true;}};
  window.dispatchEvent(restoredWarning);assert.equal(restoredWarning.prevented,true,'BFCache restore resets an earlier unload bypass');
  dirty=false;
  const loading=workspace.inspect('slow');await tick();
  assert.equal(nodes.get('workspace-detail-content').inert,true,'replacement loads lock the existing editor against late typing');
  delayedResponse({ok:true,json:async()=>({key:'slow',project_key:'slow',html:'detail'})});await loading;
  assert.equal(nodes.get('workspace-detail-content').inert,false);
  assert.equal(nodes.get('workspace-draft-indicator').hidden,true,'non-editor details clear the unsaved indicator');
  window.innerWidth=600;window.dispatchEvent({type:'resize'});workspace.hide();
  assert.equal(document.body.classList.contains('workspace-sidebar-collapsed'),true);
  nodes.get('workspace-sidebar-toggle').dispatchEvent({type:'click'});
  assert.equal(document.body.classList.contains('workspace-sidebar-collapsed'),false,'mobile filters remain reachable');
  console.log('workspace browser adapter: filters, history rollback/forward, draft retention, warning, responsive sidebar passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

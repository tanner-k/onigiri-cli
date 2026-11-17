'use strict';
// Behavioral checks for the actual controller; the view adapter replaces browser I/O.
const assert = require('node:assert/strict');
const {createController, projectColor, clampWidth} = require('../src/onigiri/web/static/workspace.js');
const tick = () => new Promise(resolve => setImmediate(resolve));
function fixture(saved={}) {
  const calls = {renders:[], urls:[], visibility:[], selections:[], preferences:[], refresh:0};
  let decision='cancel', dirty=false, pending=false, saveOK=true, requested=[];
  const editor={isDirty:()=>dirty,isPending:()=>pending,async save(){if(saveOK)dirty=false;return saveOK;}};
  const adapter={
    preferences:()=>saved, viewport:()=>1440, persist:x=>calls.preferences.push({...x}),
    render:x=>calls.renders.push({...x}), visibility:x=>calls.visibility.push({...x}),
    selection:key=>calls.selections.push(key), pushItem:key=>calls.urls.push(key),
    async fetchItem(key,edit){requested.push({key,edit});return {key,title:key,project_key:key.split('-')[0],html:key};},
    renderItem(data, edit, onSaved) { calls.onSaved=onSaved; return data ? editor : null; }, confirmLeave:async()=>decision, report(){},
    async refreshCenter(){calls.refresh++;}, pause:tick,
  };
  const c=createController(adapter);
  return {c,calls,adapter,editor,requested,setDecision:x=>decision=x,setDirty:x=>dirty=x,setPending:x=>pending=x,setSave:x=>saveOK=x};
}
(async()=>{
  const f=fixture({tab:'terminal',visible:true,width:9999,sidebarCollapsed:true});
  assert.equal(f.c.state.width,1060);assert.equal(f.c.state.sidebarCollapsed,true);
  await f.c.inspect('A-1');
  f.c.show('terminal');f.c.hide();f.c.show('details');f.c.expand();f.c.expand();
  assert.equal(f.c.state.key,'A-1');assert.deepEqual(f.calls.urls,['A-1']);
  assert.equal(f.requested.length,1,'display operations never reload or retarget an item');
  assert.equal(f.c.state.editor,f.editor);
  f.c.setTerminalIdentity({project_key:'B',title:'Agent B',status:'running'});
  await f.c.inspect('C-2');
  assert.equal(f.c.state.terminal.project_key,'B','inspection does not retarget session identity');
  assert.equal(f.c.state.current.project_key,'C');
  assert.equal(projectColor('😀'),0,'palette uses Unicode code points');
  assert.equal(projectColor('ONI'),6);assert.equal(clampWidth(9000,600),600);
  f.c.resize(500);assert.equal(f.calls.preferences.at(-1).width,500);

  f.setDirty(true);f.setDecision('cancel');
  assert.equal(await f.c.inspect('D-3'),false);assert.equal(f.c.state.key,'C-2');
  f.setDecision('save');f.setSave(false);
  assert.equal(await f.c.inspect('D-3'),false);assert.equal(f.c.state.editor,f.editor);
  f.setSave(true);
  assert.equal(await f.c.inspect('D-3'),true);assert.equal(f.c.state.key,'D-3');
  f.setDirty(true);f.setDecision('discard');
  assert.equal(await f.c.requestLeave('quit'),true);
  assert.equal(f.c.state.editor.isDirty(),true,'native quit discard is deferred until process exits');
  assert.equal(f.c.state.key,'D-3','later native cancellation retains same draft');
  await f.c.inspect('E-1',{history:false});
  assert.equal(f.calls.urls.at(-1),'D-3','Back/Forward does not push a new URL');

  const saving=fixture();await saving.c.inspect('A');saving.setDirty(true);saving.setDecision('save');
  saving.editor.save=async()=>{saving.setDirty(false);await saving.calls.onSaved();return true;};
  assert.equal(await saving.c.inspect('B'),true,'save callback must not cancel the requested navigation');
  assert.equal(saving.c.state.key,'B');

  const hidden=fixture({visible:false});
  await hidden.c.inspect('A',{history:false,show:false});
  assert.equal(hidden.c.state.visible,false,'restoring selection respects the hidden pane preference');

  const g=fixture();
  let releaseFirst;
  g.adapter.fetchItem=key=>key==='slow'?new Promise(resolve=>releaseFirst=resolve):Promise.resolve({key,project_key:key,html:key});
  const slow=g.c.inspect('slow');await tick();await g.c.inspect('fast');
  releaseFirst({key:'slow',project_key:'slow',html:'old'});await slow;
  assert.equal(g.c.state.key,'fast','stale responses cannot replace current details');
  assert.equal(g.calls.urls.length,1);

  const cancelling=fixture();await cancelling.c.inspect('A');cancelling.setDirty(true);cancelling.setDecision('discard');
  let finishLoad;cancelling.adapter.fetchItem=()=>new Promise(resolve=>finishLoad=resolve);
  const abandoned=cancelling.c.inspect('B');await tick();assert.equal(cancelling.c.state.loading,true);
  cancelling.setDecision('cancel');assert.equal(await cancelling.c.inspect('C'),false);
  assert.equal(cancelling.c.state.loading,false,'cancelled replacement unlocks the retained editor');
  finishLoad({key:'B',html:'B'});await abandoned;assert.equal(cancelling.c.state.key,'A');

  const h=fixture();await h.c.inspect('A');h.setPending(true);
  const navigation=h.c.inspect('B');await tick();assert.equal(h.c.state.key,'A');
  h.setPending(false);await navigation;assert.equal(h.c.state.key,'B','navigation waits for a pending save');
  h.adapter.fetchItem=async()=>{throw Error('Item unavailable.');};
  await h.c.inspect('missing');assert.equal(h.c.state.key,'missing');assert.match(h.c.state.error,/unavailable/);
  assert.equal(h.c.state.editor,null);
  console.log('workspace controller: selection, drafts, history, races, visibility, identity, sizing passed');
})().catch(error=>{console.error(error);process.exitCode=1;});

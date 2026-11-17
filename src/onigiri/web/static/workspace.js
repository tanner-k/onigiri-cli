/* Item navigation owns the draft; the terminal adapter owns all process lifecycle. */
(function (global) {
  'use strict';
  function projectColor(key) {
    return Array.from(String(key || '')).reduce((sum, letter) => sum + letter.codePointAt(0), 0) % 8;
  }
  function clampWidth(width, viewport) {
    if (viewport <= 700) return viewport;
    return Math.max(320, Math.min(Number(width) || 440, viewport - 380));
  }

  function createController(view) {
    const saved = view.preferences() || {};
    const state = {
      key:null, current:null, editor:null, editing:false, error:'', loading:false,
      tab:saved.tab === 'terminal' ? 'terminal' : 'details', visible:!!saved.visible,
      width:clampWidth(saved.width, view.viewport()), sidebarCollapsed:!!saved.sidebarCollapsed,
      expanded:false, terminal:null,
    };
    let version = 0, leavePromise = null, discardEditor = null;
    function remember() {
      view.persist({tab:state.tab, visible:state.visible, width:state.width, sidebarCollapsed:state.sidebarCollapsed});
    }
    function render() { view.render(state); }
    function editor() { return state.editor || view.pageEditor?.(); }
    async function requestLeave(reason) {
      if (leavePromise) return leavePromise;
      const active = editor();
      if (!active) return true;
      view.leaving?.(true);
      leavePromise = (async () => {
        if (active.isPending()) view.report('Saving… navigation will continue when the result is known.');
        while (active.isPending()) await view.pause();
        if (!active.isDirty()) return true;
        const decision = await view.confirmLeave(reason);
        if (decision === 'save') return await active.save();
        if (decision !== 'discard') return false;
        // Native Quit can still be cancelled by the later active-agent confirmation.
        if (reason !== 'quit') discardEditor = active;
        return true;
      })();
      try { return await leavePromise; } finally { leavePromise = null; view.leaving?.(false); }
    }
    function commitDiscard() {
      if (discardEditor) view.discardPage?.(discardEditor);
      discardEditor = null;
    }
    function publish() {
      view.visibility({tab:state.tab, visible:state.visible});
    }
    function show(tab) {
      if (tab) state.tab = tab;
      state.visible = true;
      if (state.tab !== 'details') state.expanded = false;
      remember(); render(); publish();
    }
    function hide() { state.visible = false; state.expanded = false; remember(); render(); publish(); }
    async function inspect(key, options = {}) {
      const editing = !!options.edit;
      if (key === state.key && editing === state.editing && !options.refresh) { show('details'); return true; }
      const request = ++version;
      if (!options.refresh && !await requestLeave(options.reason || 'item')) {
        if (request === version) { state.loading = false; discardEditor = null; render(); }
        return false;
      }
      if (request !== version) return false;
      state.loading = true; state.error = ''; render();
      let data, error = '';
      try { if (key) data = await view.fetchItem(key, editing); }
      catch (failure) { error = failure.message || 'Could not load this item. Try opening its full page.'; }
      if (request !== version) return false;
      commitDiscard();
      state.key = key; state.current = data || null; state.editing = editing && !!data;
      state.editor = null; state.error = error; state.loading = false;
      state.editor = view.renderItem(data, state.editing, async () => {
        // A committed save refreshes the center and the clean detail form only.
        let refreshFailed = false;
        try { await view.refreshCenter(); } catch (_) { refreshFailed = true; }
        if (!leavePromise && state.key === key && state.editor && !state.editor.isDirty()) {
          await inspect(key, {history:false, refresh:true});
        }
        if (refreshFailed) view.report('Saved. The center could not refresh; reload it when ready.');
      }, render);
      view.selection(key);
      if (options.history !== false) view.pushItem(key);
      if (options.show === false) { render(); publish(); } else show('details');
      return true;
    }
    const api = {
      state, show, hide, inspect, requestLeave, projectColor,
      setTerminalIdentity(identity) { state.terminal = identity; render(); },
      resize(width) { state.width = clampWidth(width, view.viewport()); remember(); render(); publish(); },
      toggleSidebar() { state.sidebarCollapsed = !state.sidebarCollapsed; remember(); render(); },
      expand() { state.expanded = !state.expanded; state.tab = 'details'; state.visible = true; remember(); render(); publish(); },
      isDirty() { const active = editor(); return !!active && (active.isDirty() || active.isPending()); },
      refresh:render,
    };
    render();
    return api;
  }

  if (typeof module !== 'undefined' && module.exports) module.exports = {createController, projectColor, clampWidth};
  if (!global.document) return;
  global.document.addEventListener('DOMContentLoaded', () => {
    const document = global.document;
    const byId = id => document.getElementById(id);
    const pane = byId('workspace-pane');
    if (!pane) return;
    const main = byId('workspace-main'), content = byId('workspace-detail-content');
    const sidebar = byId('workspace-sidebar'), divider = byId('workspace-divider');
    const toggle = byId('workspace-pane-toggle'), sidebarToggle = byId('workspace-sidebar-toggle');
    const detailsTab = byId('workspace-details-tab'), terminalTab = byId('workspace-terminal-tab');
    const message = byId('workspace-message'), dialog = byId('workspace-leave-dialog');
    const preferenceKey = 'onigiri-workspace';
    let controller, pageForm = null, pageEditor = null, opener = null, allowUnload = false, leaving = false;
    let currentURL = global.location.href, historyIndex = Number(global.history.state?.workspaceIndex) || 0;
    let ignorePop = false, popVersion = 0, dragged = false, dragTimer, sidebarOverride = false;
    const initialParams = new URL(currentURL).searchParams;
    const emit = (name, detail) => document.dispatchEvent(new CustomEvent(name, {detail}));
    function identity(node, key) {
      if (!node) return;
      node.textContent = key || '';
      node.className = 'workspace-identity' + (key ? ' project-color-' + projectColor(key) : '');
    }
    function persist(value) { try { localStorage.setItem(preferenceKey, JSON.stringify(value)); } catch (_) {} }
    function report(text) { message.textContent = text; message.hidden = !text; }
    function registerPageEditor() {
      pageForm = main.querySelector('.item-editor');
      pageEditor = pageForm && global.OnigiriItemEditor?.init(pageForm, {
        onDirty:() => controller?.refresh(),
        onSaved:async result => {
          if (pageForm.dataset.mode === 'create' || !leaving) {
            allowUnload = true;
            global.location.assign('/item/' + encodeURIComponent(result.key));
          } else {
            await refreshCenter();
          }
        },
      });
    }
    function selectedURL(url) {
      const next = new URL(url, global.location.href);
      if (controller.state.key) next.searchParams.set('inspect', controller.state.key);
      return next;
    }
    async function navigate(url) {
      if (!await controller.requestLeave('navigation')) return false;
      allowUnload = true;
      global.location.assign(selectedURL(url).href);
      return true;
    }
    function confirmLeave(reason) {
      return new Promise(resolve => {
        const previous = document.activeElement;
        byId('workspace-leave-description').textContent = reason === 'quit'
          ? 'Save before quitting? Discard takes effect only if you finish quitting.'
          : 'Save your changes before leaving this item?';
        function finish(choice) {
          dialog.removeEventListener('click', click);
          dialog.removeEventListener('cancel', cancel);
          dialog.close(); previous?.focus(); resolve(choice);
        }
        function click(event) { const button = event.target.closest('[data-draft-action]'); if (button) finish(button.dataset.draftAction); }
        function cancel(event) { event.preventDefault(); finish('cancel'); }
        dialog.addEventListener('click', click); dialog.addEventListener('cancel', cancel);
        dialog.showModal();
      });
    }
    async function refreshCenter() {
      // Sessions keep their live handlers; the adapter refreshes its existing list.
      if (main.querySelector('#sessions-page')) { emit('onigiri:center-refreshed',{root:main}); return; }
      // Supporting document editors have their own save flow and must retain their text.
      if (main.querySelector('.note-editor, .goal-editor') || (pageEditor?.isDirty())) return;
      const url = global.location.href, scroll = {top:main.scrollTop,left:main.scrollLeft};
      const disclosure = new Map(Array.from(main.querySelectorAll('details')).map((node, i) => [node.dataset.key || node.dataset.epic || node.id || String(i), node.open]));
      const boards = Array.from(main.querySelectorAll('.board')).map(node => node.scrollLeft);
      const response = await fetch(url, {headers:{'Accept':'text/html'}});
      if (!response.ok) throw Error('Center refresh failed.');
      const html = await response.text();
      if (url !== global.location.href || pageEditor?.isDirty()) return;
      const replacement = new DOMParser().parseFromString(html, 'text/html').getElementById('workspace-main');
      if (!replacement) throw Error('Center content unavailable.');
      main.replaceChildren(...Array.from(replacement.childNodes));
      global.OnigiriPage?.init(main);
      main.querySelectorAll('details').forEach((node, i) => {
        const key = node.dataset.key || node.dataset.epic || node.id || String(i);
        if (disclosure.has(key)) node.open = disclosure.get(key);
      });
      main.querySelectorAll('.board').forEach((node, i) => { node.scrollLeft = boards[i] || 0; });
      main.scrollTop = scroll.top; main.scrollLeft = scroll.left;
      registerPageEditor();
    }
    controller = createController({
      preferences() { try { return JSON.parse(localStorage.getItem(preferenceKey)) || {}; } catch (_) { return {}; } },
      viewport:() => global.innerWidth,
      persist,
      pageEditor:() => pageEditor,
      leaving:value => { leaving = value; },
      discardPage(editor) { if (editor === pageEditor && pageForm) { pageForm.reset(); pageForm.dispatchEvent(new Event('input', {bubbles:true})); } },
      pause:() => new Promise(resolve => setTimeout(resolve, 30)),
      confirmLeave, report, refreshCenter,
      async fetchItem(key, edit) {
        const params = new URLSearchParams();
        if (edit) params.set('edit','1');
        if (new URL(global.location.href).searchParams.get('show_closed') === '1') params.set('show_closed','1');
        const response = await fetch('/workspace/items/' + encodeURIComponent(key) + (params.size ? '?' + params : ''), {headers:{'Accept':'application/json'}});
        if (!response.ok) throw Error(response.status === 404 ? key + ' is unavailable. It may have been removed.' : 'Could not load ' + key + ' (' + response.status + ').');
        const data = await response.json();
        if (data.key !== key || typeof data.html !== 'string') throw Error('The item response was incomplete. Try its full page.');
        return data;
      },
      renderItem(data, editing, onSaved, onDirty) {
        content.replaceChildren();
        if (data) content.innerHTML = data.html; // Server-rendered, escaped Jinja partial.
        else if (!controller?.state.key) {
          const heading = document.createElement('h2'); heading.textContent = 'Details';
          const paragraph = document.createElement('p'); paragraph.className = 'fg-muted'; paragraph.textContent = 'Select a project or item to inspect its details here.';
          content.append(heading, paragraph);
        }
        if (pageForm) pageForm.inert = editing;
        const form = content.querySelector('.item-editor');
        return form && global.OnigiriItemEditor?.init(form, {onSaved,onDirty});
      },
      render(state) {
        if (!terminalTab && state.tab === 'terminal') state.tab = 'details';
        const sidebarWidth = global.innerWidth <= 1100 ? 200 : 232;
        const autoCollapse = global.innerWidth <= 700 || (state.visible && !state.expanded && (global.innerWidth < 1100 || global.innerWidth - state.width - sidebarWidth < 380));
        const collapsed = state.sidebarCollapsed || (autoCollapse && !sidebarOverride);
        document.body.classList.toggle('workspace-sidebar-collapsed', collapsed);
        document.body.classList.toggle('workspace-pane-open', state.visible);
        document.body.classList.toggle('workspace-pane-expanded', state.visible && state.expanded);
        document.documentElement.style.setProperty('--workspace-pane-width', state.width + 'px');
        pane.hidden = !state.visible; divider.hidden = !state.visible || state.expanded || global.innerWidth <= 700;
        sidebarToggle.setAttribute('aria-expanded', String(!collapsed));
        toggle.setAttribute('aria-expanded', String(state.visible)); toggle.textContent = state.visible ? 'Hide pane' : 'Show pane';
        byId('workspace-details').hidden = state.tab !== 'details';
        if (terminalTab) byId('workspace-terminal').hidden = state.tab !== 'terminal';
        for (const [tab, node] of [['details',detailsTab],['terminal',terminalTab]]) {
          if (node) { node.setAttribute('aria-selected', String(state.tab === tab)); node.tabIndex = state.tab === tab ? 0 : -1; }
        }
        const expand = byId('workspace-expand'); expand.hidden = state.tab !== 'details';
        expand.setAttribute('aria-pressed', String(state.expanded)); expand.textContent = state.expanded ? 'Collapse' : 'Expand';
        expand.setAttribute('aria-label', state.expanded ? 'Collapse details' : 'Expand details');
        divider.setAttribute('aria-valuenow',String(state.width)); divider.setAttribute('aria-valuemax',String(Math.max(320,global.innerWidth - 380)));
        divider.setAttribute('aria-valuetext',Math.round(state.width) + ' pixels');
        identity(byId('workspace-details-identity'),state.current?.project_key);
        identity(byId('workspace-terminal-identity'),state.terminal?.project_key);
        if (state.terminal) byId('workspace-terminal-identity').title = [state.terminal.title,state.terminal.status].filter(Boolean).join(' · ');
        const projects = new URL(global.location.href).searchParams.getAll('project');
        byId('workspace-outside').hidden = !(state.current && projects.length && !projects.includes(state.current.project_key));
        byId('workspace-draft-indicator').hidden = !state.editor?.isDirty();
        content.setAttribute('aria-busy',String(state.loading));
        // Consent applies to this draft snapshot; prevent new typing until replacement.
        content.inert = state.loading;
        if (pageForm) pageForm.inert = state.loading || state.editing;
        if (state.loading || state.error) report(state.loading ? 'Loading item…' : state.error);
        else if (/^(Loading item|Saving… navigation)/.test(message.textContent)) report('');
        sidebar.querySelectorAll('[data-inspect]').forEach(link => {
          if (link.dataset.inspect === state.key) link.setAttribute('aria-current','true');
          else link.removeAttribute('aria-current');
        });
      },
      visibility:detail => emit('onigiri:pane-visibility',detail),
      selection:key => emit('onigiri:item-selection',{key}),
      pushItem(key) {
        const url = new URL(global.location.href);
        if (key) url.searchParams.set('inspect',key); else url.searchParams.delete('inspect');
        if (url.href !== global.location.href) global.history.pushState({...global.history.state,workspaceIndex:++historyIndex},'',url);
        currentURL = url.href;
      },
    });
    global.OnigiriWorkspace = {
      show:controller.show, hide() { controller.hide(); opener?.focus({preventScroll:true}); },
      inspect:controller.inspect, setTerminalIdentity:controller.setTerminalIdentity, projectColor,
      async requestLeave(reason) { const allowed = await controller.requestLeave(reason); if (allowed && reason === 'reload') allowUnload = true; return allowed; },
    };
    document.body.classList.add('workspace-ready');
    toggle.hidden = false; sidebarToggle.hidden = false;
    registerPageEditor(); controller.refresh();
    global.history.replaceState({...global.history.state,workspaceIndex:historyIndex},'',currentURL);
    toggle.addEventListener('click', () => {
      if (controller.state.visible) global.OnigiriWorkspace.hide();
      else { opener = toggle; controller.show(); (controller.state.tab === 'terminal' ? terminalTab : detailsTab)?.focus(); }
    });
    byId('workspace-close').addEventListener('click',global.OnigiriWorkspace.hide);
    sidebarToggle.addEventListener('click',() => {
      if (global.innerWidth <= 700 && controller.state.visible) controller.hide();
      const collapsed = document.body.classList.contains('workspace-sidebar-collapsed');
      sidebarOverride = collapsed;
      if (controller.state.sidebarCollapsed === collapsed) controller.toggleSidebar();
      else controller.refresh();
      if (collapsed && controller.state.visible) controller.resize(Math.min(controller.state.width,global.innerWidth - (global.innerWidth <= 1100 ? 200 : 232) - 380));
    });
    byId('workspace-expand').addEventListener('click',controller.expand);
    detailsTab.addEventListener('click',() => controller.show('details'));
    terminalTab?.addEventListener('click',() => controller.show('terminal'));
    pane.querySelector('[role=tablist]').addEventListener('keydown', event => {
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      const tab = event.key === 'Home' ? detailsTab : event.key === 'End' ? (terminalTab || detailsTab) : (document.activeElement === detailsTab ? (terminalTab || detailsTab) : detailsTab);
      controller.show(tab === detailsTab ? 'details' : 'terminal'); tab.focus();
    });
    divider.addEventListener('keydown', event => {
      const step = event.shiftKey ? 50 : 20;
      if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
      event.preventDefault();
      controller.resize(event.key === 'Home' ? 320 : event.key === 'End' ? global.innerWidth : controller.state.width + (event.key === 'ArrowLeft' ? step : -step));
    });
    divider.addEventListener('pointerdown', event => { event.preventDefault(); divider.setPointerCapture(event.pointerId); });
    divider.addEventListener('pointermove', event => { if (divider.hasPointerCapture(event.pointerId)) controller.resize(global.innerWidth - event.clientX); });
    divider.addEventListener('pointerup', event => { if (divider.hasPointerCapture(event.pointerId)) divider.releasePointerCapture(event.pointerId); });
    global.addEventListener('resize',() => { sidebarOverride = false; controller.resize(controller.state.width); });
    document.addEventListener('dragstart',() => { dragged = true; clearTimeout(dragTimer); });
    document.addEventListener('dragend',() => { dragTimer = setTimeout(() => { dragged = false; },200); });
    document.addEventListener('click', event => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || dragged) return;
      const link = event.target.closest('a[href]');
      if (!link || link.target || link.hasAttribute('download')) return;
      const url = new URL(link.href, global.location.href);
      if (url.origin !== global.location.origin || !['http:','https:'].includes(url.protocol)) return;
      if (link.dataset.sessionLaunch !== undefined) {
        event.preventDefault(); opener = link;
        emit('onigiri:session-launch',{key:link.dataset.sessionLaunch}); controller.show('terminal'); return;
      }
      const itemMatch = url.pathname.match(/^\/item\/([^/]+)(\/edit)?$/);
      if (itemMatch && !link.hasAttribute('data-workspace-full-page')) {
        event.preventDefault(); opener = link;
        controller.inspect(decodeURIComponent(itemMatch[1]), {edit:!!itemMatch[2]}); return;
      }
      if (url.pathname === global.location.pathname && url.search === global.location.search && url.hash) return;
      event.preventDefault(); navigate(url);
    });
    document.addEventListener('submit', async event => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement) || form.method.toLowerCase() !== 'get' || event.defaultPrevented) return;
      event.preventDefault();
      const fields = new FormData(form);
      if (event.submitter?.name) fields.append(event.submitter.name,event.submitter.value);
      const url = new URL(form.action,global.location.href); url.search = new URLSearchParams(fields).toString();
      if (!await navigate(url)) {
        // A cancelled auto-filter must continue showing the actual center scope.
        const params = new URL(global.location.href).searchParams;
        form.querySelectorAll('input[type=checkbox]').forEach(input => { input.checked = params.getAll(input.name).includes(input.value); });
      }
    });
    global.addEventListener('popstate', async event => {
      if (ignorePop) { ignorePop = false; return; }
      const request = ++popVersion;
      const target = new URL(global.location.href), previousURL = currentURL, previousIndex = historyIndex;
      const targetIndex = Number(event.state?.workspaceIndex);
      const allowed = await controller.inspect(target.searchParams.get('inspect'),{history:false,reason:'history'});
      if (request !== popVersion) return;
      if (allowed) {
        currentURL = target.href; historyIndex = Number.isFinite(targetIndex) ? targetIndex : previousIndex;
      } else if (Number.isFinite(targetIndex) && targetIndex !== previousIndex) {
        ignorePop = true; global.history.go(previousIndex - targetIndex);
      } else global.history.replaceState({...global.history.state,workspaceIndex:previousIndex},'',previousURL);
    });
    global.addEventListener('pageshow',() => { allowUnload = false; });
    global.addEventListener('beforeunload',event => {
      if (allowUnload || !controller.isDirty()) return;
      event.preventDefault(); event.returnValue = '';
    });
    if (initialParams.get('inspect')) controller.inspect(initialParams.get('inspect'),{history:false,show:controller.state.visible});
    else queueMicrotask(() => emit('onigiri:pane-visibility',{tab:controller.state.tab,visible:controller.state.visible}));
  });
})(typeof window !== 'undefined' ? window : globalThis);

/* Real PTY transport; server processes survive document and terminal lifetimes. */
(function (root) {
  "use strict";

  class SessionTransport {
    constructor({ request, onOutput, onSession, onError, schedule = (callback, delay) => setTimeout(callback, delay), cancel = (timer) => clearTimeout(timer) }) {
      Object.assign(this, { request, onOutput, onSession, onError, schedule, cancel });
      this.id = null;
      this.generation = 0;
      this.cursor = 0;
      this.inFlight = false;
      this.inputQueue = Promise.resolve();
      this.inputFault = false;
      this.paused = false;
    }
    select(id, { paused = false } = {}) {
      this.close();
      this.id = id;
      this.cursor = 0;
      this.inputFault = false;
      this.paused = paused;
      this.poll();
    }
    close() {
      this.id = null;
      this.generation += 1;
      this.cancel(this.timer);
    }
    pause() {
      if (this.paused) return;
      this.paused = true;
      this.cancel(this.timer);
    }
    resume() {
      if (!this.paused) return;
      this.paused = false;
      this.poll();
    }
    async poll() {
      if (!this.id || this.paused || this.inFlight) return;
      const id = this.id, generation = this.generation;
      this.inFlight = true;
      let delay = 300;
      try {
        const output = await this.request(`/api/sessions/${encodeURIComponent(id)}/output?after=${this.cursor}`);
        if (generation !== this.generation || this.paused) return;
        this.onOutput(output.data, output.reset);
        this.cursor = output.cursor;
        this.onSession(output.session);
      } catch (error) {
        if (generation === this.generation) this.onError(error);
        delay = 2000;
      } finally {
        this.inFlight = false;
        if (this.id && !this.paused) {
          if (generation !== this.generation) this.poll();
          else this.timer = this.schedule(() => this.poll(), delay);
        }
      }
    }
    input(data) {
      if (this.paused) return this.inputQueue;
      const id = this.id, generation = this.generation;
      this.inputQueue = this.inputQueue.then(async () => {
        if (!id || generation !== this.generation || this.inputFault) return;
        try {
          await this.request(`/api/sessions/${encodeURIComponent(id)}/input`, { data });
        } catch (error) {
          if (generation === this.generation) {
            this.inputFault = true;
            this.onError(new Error(`${error.message} Input paused; reconnect before typing again.`));
          }
        }
      });
      return this.inputQueue;
    }
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { SessionTransport };
  if (!root.document) return;

  root.document.addEventListener("DOMContentLoaded", () => {
    const $ = (id) => document.getElementById(id);
    if (!$('terminal-drawer')) return;
    const page = $('sessions-page'), screen = $('terminal-screen');
    const attachment = $('session-attachment'), provider = $('session-provider'), start = $('session-start');
    const projects = page ? JSON.parse(page.dataset.projects || '[]') : [];
    let terminal, fitAddon, resizeObserver, selected, connecting = 0, lifecyclePending = false, focusDirty = false;
    let paneVisible = !$('workspace-pane')?.hidden && !$('workspace-terminal')?.hidden;
    let launchMode = false, launchScope = null, launchExplicit = false, inspectedKey = null, launchGeneration = 0, launchPending = false, showingLaunch = false;
    let launchItems = [], providerOptions = [], launchProvider = null, providerFallback = '', availableProvider = false, optionsReady = false;
    const providerLabel = id => ({claude:'Claude Code',codex:'Codex',shell:'Shell'}[id] || id);
    let listGeneration = 0, lastList = null;
    const storageKey = 'onigiri.agent-session';
    const stored = (value) => { try { if (value === undefined) return localStorage.getItem(storageKey); localStorage.setItem(storageKey, JSON.stringify(value)); } catch (_) { /* Private browsing may disable storage. */ } return null; };
    const message = (element, text, error = false) => { element.textContent = text; element.classList.toggle('session-error', error); };
    async function request(url, body) {
      let response;
      try {
        response = await fetch(url, { credentials: 'same-origin', cache: 'no-store', ...(body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }) });
      } catch (_) { throw new Error('Could not reach Onigiri.'); }
      let data;
      try { data = await response.json(); } catch (_) { throw new Error(`Unexpected response (${response.status}).`); }
      if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.error || `Request failed (${response.status}).`);
      return data;
    }
    const terminalVisible = () => paneVisible && !launchMode && !document.hidden;
    function disposeTerminal() {
      resizeObserver?.disconnect();
      resizeObserver = null;
      terminal?.dispose();
      terminal = null;
      fitAddon = null;
      screen.replaceChildren();
    }
    function panels() {
      $('terminal-empty').hidden = !!selected || launchMode;
      $('terminal-launch').hidden = !launchMode;
      $('terminal-session').hidden = !selected || launchMode;
      $('terminal-return').hidden = !selected;
    }
    function publishIdentity(session) {
      root.OnigiriWorkspace?.setTerminalIdentity({project_key: session.project_key, title: `${providerLabel(session.provider)} · ${session.item_key}`, status: session.status});
    }
    function updateSession(session) {
      if (!session || !selected || session.id !== selected.id) return;
      selected = session;
      $('terminal-title').textContent = `${providerLabel(session.provider)} · ${session.item_key}`;
      $('terminal-status').textContent = session.status;
      $('terminal-attachment').textContent = `Project: ${session.project_key || ''} · Attachment: ${session.item_key} · ${session.item_title} · ${session.cwd}`;
      $('terminal-stop').hidden = session.status !== 'running';
      const shell = session.provider === 'shell';
      $('terminal-stop').textContent = shell ? 'Stop shell' : 'Stop agent';
      $('terminal-return').textContent = shell ? 'Return to shell' : 'Return to agent';
      $('terminal-resume').textContent = shell ? 'Open new shell' : 'Resume conversation';
      $('terminal-resume').hidden = session.status === 'running' || (!shell && !session.can_resume);
      $('terminal-help').textContent = shell
        ? 'Hiding this pane keeps the shell running. Exiting an agent returns to the shell prompt. Stop closes the shell and its commands; Open new shell starts fresh in its original launch directory.'
        : 'Hiding this pane or navigating keeps the agent running. Stop ends the process; resume reopens its saved conversation when available.';
      if (!focusDirty) $('terminal-task').value = session.task_key || '';
      if (session.error) message($('terminal-message'), session.error, true);
      else if (session.status !== 'running') message($('terminal-message'), shell ? 'Shell ended. Open new shell starts a fresh shell in the original launch directory; previous jobs and environment are not restored.' : session.can_resume ? 'Process stopped. Resume reopens this saved conversation.' : 'Process ended. No resumable conversation ID was recorded.');
      terminal?.options && (terminal.options.disableStdin = session.status !== 'running');
      publishIdentity(session);
    }
    const transport = new SessionTransport({
      request,
      onOutput(data, reset) { if (reset) terminal?.reset(); if (data) terminal?.write(data); },
      onSession: updateSession,
      onError(error) { message($('terminal-message'), error.message, true); },
    });
    function resize() {
      if (!terminal || !fitAddon || !selected || !terminalVisible()) return;
      fitAddon.fit();
      if (selected.status === 'running') {
        const id = selected.id, generation = connecting;
        request(`/api/sessions/${encodeURIComponent(id)}/resize`, { cols: terminal.cols, rows: terminal.rows }).catch(error => {
          if (generation === connecting) message($('terminal-message'), error.message, true);
        });
      }
    }
    function syncVisibility() {
      if (terminalVisible() && terminal) { transport.resume(); resize(); }
      else transport.pause();
      if (selected) stored({id: selected.id});
    }
    document.addEventListener('onigiri:pane-visibility', event => {
      paneVisible = event.detail.visible && event.detail.tab === 'terminal';
      syncVisibility();
    });
    document.addEventListener('visibilitychange', () => {
      syncVisibility();
      if (page && !document.hidden) loadList();
    });
    async function taskOptions(session, generation) {
      try {
        const result = await request(`/api/sessions/options?scope=${encodeURIComponent(session.item_key)}`);
        if (generation !== connecting) return;
        const select = $('terminal-task'), value = focusDirty ? select.value : session.task_key || '';
        select.replaceChildren(new Option('No task selected', ''));
        for (const item of result.items.filter(item => item.kind === 'task')) select.add(new Option(`${item.key} · ${item.title}`, item.key));
        if (value && !Array.from(select.options).some(option => option.value === value)) select.add(new Option(value, value));
        select.value = value;
      } catch (error) { if (generation === connecting) message($('terminal-message'), `Could not load task focus: ${error.message}`, true); }
    }
    async function connect(id, {reveal = true} = {}) {
      const generation = ++connecting, sameSession = selected?.id === id;
      if (!sameSession) {
        focusDirty = false;
        $('terminal-task').replaceChildren(new Option('No task selected', ''));
        transport.close();
        disposeTerminal();
      }
      selected = sameSession ? selected : {id};
      launchMode = false;
      panels();
      if (reveal) root.OnigiriWorkspace?.show('terminal');
      message($('terminal-message'), 'Connecting…');
      try {
        const session = await request(`/api/sessions/${encodeURIComponent(id)}`);
        if (generation !== connecting) return;
        selected = session;
        if (!root.Terminal || !root.FitAddon) throw new Error('Terminal assets did not load. Reload this page to retry.');
        if (!terminal) {
          terminal = new root.Terminal({ cursorBlink: true, scrollback: 5000, screenReaderMode: true, fontSize: 13, theme: { background: '#16181b', foreground: '#e8e8e8' } });
          fitAddon = new root.FitAddon.FitAddon();
          terminal.loadAddon(fitAddon);
          terminal.open(screen);
          terminal.onData(data => transport.input(data));
          if (root.ResizeObserver) { resizeObserver = new root.ResizeObserver(resize); resizeObserver.observe(screen); }
        }
        message($('terminal-message'), '');
        updateSession(session);
        if (transport.id !== id) transport.select(id, {paused: !terminalVisible()});
        else { transport.inputFault = false; transport.pause(); }
        taskOptions(session, generation);
        syncVisibility();
        if (reveal && terminalVisible()) terminal.focus();
      } catch (error) {
        if (generation === connecting) message($('terminal-message'), error.message, true);
      }
    }
    $('terminal-reconnect').addEventListener('click', () => { if (selected) connect(selected.id); });
    $('terminal-return').addEventListener('click', () => { launchMode = false; panels(); syncVisibility(); if (terminalVisible()) terminal?.focus(); });
    $('terminal-new').addEventListener('click', () => openLaunch(inspectedKey || selected?.item_key));
    root.addEventListener('resize', resize);
    root.addEventListener('pagehide', () => { ++connecting; transport.close(); disposeTerminal(); });
    root.addEventListener('pageshow', event => { if (event.persisted && selected) connect(selected.id, {reveal: false}); });
    async function lifecycle(action, id, shell = false) {
      if (lifecyclePending || launchPending) return;
      if (action === 'stop' && !root.confirm(shell ? 'Stop this shell and its running commands? You can open a fresh shell afterward.' : 'Stop this agent process? You can resume later if its conversation ID has been recorded.')) return;
      lifecyclePending = true;
      $('terminal-stop').disabled = $('terminal-resume').disabled = true;
      updateStart();
      try {
        let session;
        if (action === 'reopen') {
          const previous = await request(`/api/sessions/${encodeURIComponent(id)}`);
          if (previous.provider !== 'shell') throw new Error('Only a shell can be reopened this way.');
          session = await request('/api/sessions', {item_key:previous.item_key,provider:'shell',cwd:previous.cwd,task_key:previous.task_key || null,prompt:''});
          launchProvider = 'shell';
        } else session = await request(`/api/sessions/${encodeURIComponent(id)}/${action}`, {});
        if (action === 'resume' || action === 'reopen') await connect(session.id);
        else if (selected?.id === id) updateSession(session);
        if (page) await loadList();
      } catch (error) {
        const notice = error.message + (action === 'reopen' ? ' Check saved sessions before retrying.' : '');
        message($('terminal-message'), notice, true);
        if (page) message($('session-list-message'), notice, true);
      } finally { lifecyclePending = false; $('terminal-stop').disabled = $('terminal-resume').disabled = false; updateStart(); }
    }
    $('terminal-stop').addEventListener('click', () => selected && lifecycle('stop', selected.id, selected.provider === 'shell'));
    $('terminal-resume').addEventListener('click', () => selected && lifecycle(selected.provider === 'shell' ? 'reopen' : 'resume', selected.id));
    $('terminal-task').addEventListener('change', () => { focusDirty = true; });
    $('terminal-focus').addEventListener('submit', async event => {
      event.preventDefault();
      if (!selected) return;
      const button = event.target.querySelector('button'), id = selected.id, generation = connecting, value = $('terminal-task').value;
      if (button.disabled) return;
      button.disabled = true;
      try {
        const session = await request(`/api/sessions/${encodeURIComponent(id)}/focus`, {task_key: value || null});
        if (generation !== connecting) return;
        if ($('terminal-task').value === value) focusDirty = false;
        updateSession(session);
        message($('terminal-message'), 'Task focus saved. Attachment stays the same.');
        if (page) await loadList();
      } catch (error) { if (generation === connecting) message($('terminal-message'), error.message, true); }
      finally { button.disabled = false; }
    });
    function button(text, action) { const element = document.createElement('button'); element.type = 'button'; element.textContent = text; element.addEventListener('click', action); return element; }
    async function loadList() {
      const generation = ++listGeneration;
      try {
        const scope = $('session-scope').value;
        const scopes = scope ? [scope] : projects.length ? projects : [''];
        const results = await Promise.all(scopes.map(key => request(`/api/sessions${key ? `?scope=${encodeURIComponent(key)}` : ''}`)));
        const result = {sessions: Array.from(new Map(results.flatMap(result => result.sessions).map(session => [session.id, session])).values())};
        if (generation !== listGeneration) return;
        message($('session-list-message'), result.sessions.length ? '' : 'No sessions here yet. Choose an item to start one.');
        const snapshot = JSON.stringify(result.sessions);
        if (snapshot === lastList) return;
        lastList = snapshot;
        const list = $('session-list'); list.replaceChildren();
        for (const session of result.sessions) {
          const card = document.createElement('article'); card.className = 'session-card';
          const color = root.OnigiriWorkspace?.projectColor(session.project_key);
          if (color !== undefined) card.classList.add(`project-color-${color}`);
          const title = document.createElement('h3'); title.textContent = `${session.item_key} · ${session.item_title}`;
          const meta = document.createElement('p'); meta.textContent = `${session.project_key || ''} · ${providerLabel(session.provider)} · ${session.status} · Current task focus: ${session.task_key || 'none'}`;
          const cwd = document.createElement('p'); cwd.className = 'fg-muted'; cwd.textContent = session.cwd;
          card.append(title, meta, cwd, button('Open terminal', () => connect(session.id)));
          if (session.status === 'running') card.append(button(session.provider === 'shell' ? 'Stop shell' : 'Stop agent', () => lifecycle('stop', session.id, session.provider === 'shell')));
          else if (session.provider === 'shell') card.append(button('Open new shell', () => lifecycle('reopen', session.id)));
          else if (session.can_resume) card.append(button('Resume conversation', () => lifecycle('resume', session.id)));
          if (session.error) { const error = document.createElement('p'); error.className = 'session-error'; error.textContent = session.error; card.append(error); }
          list.append(card);
        }
      } catch (error) { if (generation === listGeneration) message($('session-list-message'), error.message, true); }
    }
    function updateStart() { start.disabled = launchPending || lifecyclePending || !optionsReady || !availableProvider || !attachment.value; }
    function providerChanged() {
      const shell = provider.value === 'shell';
      availableProvider = providerOptions.some(option => option.id === provider.value && option.available);
      $('session-prompt-field').hidden = shell;
      $('session-prompt').disabled = shell;
      start.textContent = shell ? 'Open shell' : 'Start session';
      const notices = providerOptions.filter(option => option.reason || !option.available).map(option => `${option.label}: ${option.reason || 'unavailable'}`);
      if (providerFallback) notices.unshift(providerFallback);
      if (shell) notices.push('A regular shell stays open after commands exit. Run Claude Code or Codex here when you need them.');
      $('session-provider-help').textContent = notices.join(' · ');
      updateStart();
    }
    provider.addEventListener('change', () => { launchProvider = provider.value; providerFallback = ''; providerChanged(); });
    function attachmentChanged() {
      const item = launchItems.find(item => item.key === attachment.value);
      $('session-cwd').value = item?.repo_path || '';
      updateStart();
    }
    attachment.addEventListener('change', attachmentChanged);
    async function openLaunch(key, {reveal = true, explicit = true} = {}) {
      if (!key || launchPending) return;
      const generation = ++launchGeneration;
      launchScope = key;
      launchExplicit = explicit;
      launchMode = true;
      optionsReady = false;
      panels();
      syncVisibility();
      if (reveal) {
        showingLaunch = true;
        root.OnigiriWorkspace?.show('terminal');
        showingLaunch = false;
      }
      updateStart();
      message($('session-launch-message'), 'Loading attachment and terminal options…');
      try {
        const [options, capabilities] = await Promise.all([request(`/api/sessions/options?scope=${encodeURIComponent(key)}`), request('/api/sessions/capabilities')]);
        if (generation !== launchGeneration) return;
        launchItems = options.items;
        attachment.replaceChildren();
        for (const item of launchItems) attachment.add(new Option(`${item.key} · ${item.kind} · ${item.title}`, item.key));
        attachment.value = launchItems.some(item => item.key === key) ? key : '';
        if (!selected) {
          const item = launchItems.find(item => item.key === key);
          root.OnigiriWorkspace?.setTerminalIdentity({project_key: item?.path.split('/')[0], title: key, status: 'Ready to start'});
        }
        optionsReady = true;
        providerOptions = capabilities.providers;
        const preferred = launchProvider || capabilities.preferred_provider;
        const available = providerOptions.find(option => option.id === preferred && option.available) || providerOptions.find(option => option.available);
        provider.replaceChildren();
        for (const entry of providerOptions) { const option = new Option(`${entry.label}${entry.available ? '' : ' (unavailable)'}`, entry.id); option.disabled = !entry.available; provider.add(option); }
        provider.disabled = !available;
        provider.value = available?.id || '';
        providerFallback = preferred && available && preferred !== available.id ? `${providerLabel(preferred)} is unavailable. Using ${available.label} for this launch.` : '';
        providerChanged();
        attachmentChanged();
        message($('session-launch-message'), available ? '' : 'No terminal type is available. Check your shell or install Claude Code or Codex, then relaunch Onigiri.', !available);
      } catch (error) {
        if (generation === launchGeneration) { updateStart(); message($('session-launch-message'), error.message, true); }
      }
    }
    document.addEventListener('onigiri:session-launch', event => openLaunch(event.detail.key));
    document.addEventListener('onigiri:item-selection', event => {
      if (inspectedKey === event.detail.key) return;
      inspectedKey = event.detail.key;
      if (!selected && !showingLaunch && !launchExplicit) {
        if (inspectedKey && launchScope !== inspectedKey) openLaunch(inspectedKey, {reveal: false, explicit: false});
        else if (!inspectedKey) {
          ++launchGeneration;
          launchScope = null;
          launchMode = false;
          panels();
          root.OnigiriWorkspace?.setTerminalIdentity({project_key: '', title: '', status: ''});
          syncVisibility();
        }
      }
    });
    $('session-launch').addEventListener('submit', async event => {
      event.preventDefault();
      if (start.disabled || launchPending || lifecyclePending) return;
      const data = new FormData(event.target);
      launchPending = true;
      updateStart();
      message($('session-launch-message'), provider.value === 'shell' ? 'Opening shell…' : 'Starting agent…');
      try {
        const launchType = data.get('provider');
        const session = await request('/api/sessions', {item_key: data.get('item_key'), provider: launchType, cwd: data.get('cwd'), prompt: launchType === 'shell' ? '' : data.get('prompt') || ''});
        launchProvider = launchType;
        message($('session-launch-message'), 'Session started.');
        await connect(session.id);
        if (page) await loadList();
      } catch (error) {
        message($('session-launch-message'), `${error.message} Check saved sessions before retrying.`, true);
        if (page) loadList();
      } finally { launchPending = false; updateStart(); }
    });
    if (page) {
      document.addEventListener('onigiri:center-refreshed', () => { lastList = null; loadList(); });
      document.querySelectorAll('[data-planning-scope]').forEach(element => element.addEventListener('click', () => openLaunch(element.dataset.planningScope)));
      $('sessions-refresh').addEventListener('click', loadList);
      $('session-scope').addEventListener('change', loadList);
      loadList();
      const listTimer = setInterval(() => { if (!document.hidden) loadList(); }, 4000);
      root.addEventListener('pagehide', () => clearInterval(listTimer));
    }
    panels();
    try { const saved = JSON.parse(stored() || 'null'); if (saved?.id) connect(saved.id, {reveal: false}); } catch (_) { /* A stale local preference must not block the page. */ }
    if (page?.dataset.scope) openLaunch(page.dataset.scope);
  });
})(typeof window === 'undefined' ? globalThis : window);

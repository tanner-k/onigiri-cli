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
    }
    select(id) {
      this.close();
      this.id = id;
      this.cursor = 0;
      this.inputFault = false;
      this.poll();
    }
    close() {
      this.id = null;
      this.generation += 1;
      this.cancel(this.timer);
    }
    async poll() {
      if (!this.id || this.inFlight) return;
      const id = this.id, generation = this.generation;
      this.inFlight = true;
      let delay = 300;
      try {
        const output = await this.request(`/api/sessions/${encodeURIComponent(id)}/output?after=${this.cursor}`);
        if (generation !== this.generation) return;
        this.onOutput(output.data, output.reset);
        this.cursor = output.cursor;
        this.onSession(output.session);
      } catch (error) {
        if (generation === this.generation) this.onError(error);
        delay = 2000;
      } finally {
        this.inFlight = false;
        if (this.id) {
          if (generation !== this.generation) this.poll();
          else this.timer = this.schedule(() => this.poll(), delay);
        }
      }
    }
    input(data) {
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
    const drawer = $("terminal-drawer");
    if (!drawer) return;
    const page = $("sessions-page"), screen = $("terminal-screen");
    let terminal, fitAddon, resizeObserver, selected, connecting = 0, lifecyclePending = false, focusDirty = false;
    const items = page ? JSON.parse($("session-options").textContent) : [];
    const projects = page ? JSON.parse(page.dataset.projects || "[]") : [];
    let listGeneration = 0, lastList = null;
    const storageKey = "onigiri.agent-session";
    const stored = (value) => { try { if (value === undefined) return localStorage.getItem(storageKey); localStorage.setItem(storageKey, JSON.stringify(value)); } catch (_) { /* Private browsing may disable storage. */ } return null; };
    const message = (element, text, error = false) => { element.textContent = text; element.classList.toggle("session-error", error); };
    async function request(url, body) {
      let response;
      try {
        response = await fetch(url, { credentials: "same-origin", cache: "no-store", ...(body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }) });
      } catch (_) { throw new Error("Could not reach Onigiri."); }
      let data;
      try { data = await response.json(); } catch (_) { throw new Error(`Unexpected response (${response.status}).`); }
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : data.error || `Request failed (${response.status}).`);
      return data;
    }
    function disposeTerminal() {
      resizeObserver?.disconnect();
      resizeObserver = null;
      terminal?.dispose();
      terminal = null;
      fitAddon = null;
      screen.replaceChildren();
    }
    function showDrawer(show) {
      drawer.hidden = !show;
      document.body.classList.toggle("terminal-visible", show);
      if (!show) document.body.style.paddingBottom = "";
      $("terminal-reopen").hidden = show || !selected;
      if (selected) stored({ id: selected.id, open: show });
    }
    function updateSession(session) {
      if (!session || !selected || session.id !== selected.id) return;
      selected = session;
      $("terminal-title").textContent = `${session.provider === "claude" ? "Claude Code" : "Codex"} · ${session.item_key}`;
      $("terminal-status").textContent = session.status;
      $("terminal-attachment").textContent = `Attachment: ${session.item_key} · ${session.item_title} · ${session.cwd}`;
      $("terminal-stop").hidden = session.status !== "running";
      $("terminal-resume").hidden = session.status === "running" || !session.can_resume;
      if (!focusDirty) $("terminal-task").value = session.task_key || "";
      if (session.error) message($("terminal-message"), session.error, true);
      else if (session.status !== "running") message($("terminal-message"), session.can_resume ? "Process stopped. Resume reopens this saved conversation." : "Process ended. No resumable conversation ID was recorded.");
      terminal?.options && (terminal.options.disableStdin = session.status !== "running");
    }
    const transport = new SessionTransport({
      request,
      onOutput(data, reset) { if (reset) terminal?.reset(); if (data) terminal?.write(data); },
      onSession: updateSession,
      onError(error) { message($("terminal-message"), error.message, true); },
    });
    function resize() {
      if (!terminal || !fitAddon || !selected || drawer.hidden) return;
      fitAddon.fit();
      document.body.style.paddingBottom = `${drawer.getBoundingClientRect().height}px`;
      if (selected.status === "running") request(`/api/sessions/${encodeURIComponent(selected.id)}/resize`, { cols: terminal.cols, rows: terminal.rows }).catch(error => message($("terminal-message"), error.message, true));
    }
    async function taskOptions(session, generation) {
      try {
        const result = await request(`/api/sessions/options?scope=${encodeURIComponent(session.item_key)}`);
        if (generation !== connecting) return;
        const select = $("terminal-task");
        select.replaceChildren(new Option("No task selected", ""));
        for (const item of result.items.filter(item => item.kind === "task")) select.add(new Option(`${item.key} · ${item.title}`, item.key));
        if (session.task_key && !Array.from(select.options).some(option => option.value === session.task_key)) select.add(new Option(session.task_key, session.task_key));
        select.value = session.task_key || "";
      } catch (error) { if (generation === connecting) message($("terminal-message"), `Could not load task focus: ${error.message}`, true); }
    }
    async function connect(id) {
      const generation = ++connecting;
      selected = { id };
      focusDirty = false;
      $("terminal-task").replaceChildren(new Option("No task selected", ""));
      transport.close();
      disposeTerminal();
      message($("terminal-message"), "Connecting…");
      showDrawer(true);
      try {
        const session = await request(`/api/sessions/${encodeURIComponent(id)}`);
        if (generation !== connecting) return;
        selected = session;
        if (!root.Terminal || !root.FitAddon) throw new Error("Terminal assets did not load. Reload this page to retry.");
        terminal = new root.Terminal({ cursorBlink: true, scrollback: 5000, screenReaderMode: true, fontSize: 13, theme: { background: "#16181b", foreground: "#e8e8e8" } });
        fitAddon = new root.FitAddon.FitAddon();
        terminal.loadAddon(fitAddon);
        terminal.open(screen);
        terminal.onData(data => transport.input(data));
        showDrawer(true);
        message($("terminal-message"), "");
        updateSession(session);
        transport.select(id);
        taskOptions(session, generation);
        if (root.ResizeObserver) { resizeObserver = new ResizeObserver(resize); resizeObserver.observe(screen); }
        resize();
        terminal.focus();
      } catch (error) {
        if (generation === connecting) message($("terminal-message"), error.message, true);
      }
    }
    function hide() { ++connecting; transport.close(); disposeTerminal(); showDrawer(false); }
    $("terminal-close").addEventListener("click", hide);
    $("terminal-reopen").addEventListener("click", () => { if (selected) connect(selected.id); });
    $("terminal-reconnect").addEventListener("click", () => { if (selected) connect(selected.id); });
    $("terminal-height").addEventListener("input", event => {
      screen.style.height = `${event.target.value}vh`;
      resize();
    });
    root.addEventListener("resize", resize);
    root.addEventListener("pagehide", () => { transport.close(); disposeTerminal(); });
    async function lifecycle(action, id) {
      if (lifecyclePending) return;
      if (action === "stop" && !root.confirm("Stop this agent process? You can resume later if its conversation ID has been recorded.")) return;
      lifecyclePending = true;
      $("terminal-stop").disabled = $("terminal-resume").disabled = true;
      try {
        const session = await request(`/api/sessions/${encodeURIComponent(id)}/${action}`, {});
        if (action === "resume") await connect(session.id);
        else if (selected?.id === id) updateSession(session);
        if (page) await loadList();
      } catch (error) { message(page ? $("session-list-message") : $("terminal-message"), error.message, true); }
      finally { lifecyclePending = false; $("terminal-stop").disabled = $("terminal-resume").disabled = false; }
    }
    $("terminal-stop").addEventListener("click", () => selected && lifecycle("stop", selected.id));
    $("terminal-resume").addEventListener("click", () => selected && lifecycle("resume", selected.id));
    $("terminal-task").addEventListener("change", () => { focusDirty = true; });
    $("terminal-focus").addEventListener("submit", async event => {
      event.preventDefault();
      if (!selected) return;
      const button = event.target.querySelector("button"), id = selected.id;
      button.disabled = true;
      try { const session = await request(`/api/sessions/${encodeURIComponent(id)}/focus`, { task_key: $("terminal-task").value || null }); focusDirty = false; updateSession(session); message($("terminal-message"), "Task focus saved. Attachment stays the same."); if (page) await loadList(); }
      catch (error) { message($("terminal-message"), error.message, true); }
      finally { button.disabled = false; }
    });
    function button(text, action) { const element = document.createElement("button"); element.type = "button"; element.textContent = text; element.addEventListener("click", action); return element; }
    async function loadList() {
      const generation = ++listGeneration;
      try {
        const scope = $("session-scope").value;
        const scopes = scope ? [scope] : projects.length ? projects : [""];
        const results = await Promise.all(scopes.map(key => request(`/api/sessions${key ? `?scope=${encodeURIComponent(key)}` : ""}`)));
        const result = { sessions: Array.from(new Map(results.flatMap(result => result.sessions).map(session => [session.id, session])).values()) };
        if (generation !== listGeneration) return;
        message($("session-list-message"), result.sessions.length ? "" : "No sessions here yet. Start one above.");
        const snapshot = JSON.stringify(result.sessions);
        if (snapshot === lastList) return;
        lastList = snapshot;
        const list = $("session-list"); list.replaceChildren();
        for (const session of result.sessions) {
          const card = document.createElement("article"); card.className = "session-card";
          const title = document.createElement("h3"); title.textContent = `${session.item_key} · ${session.item_title}`;
          const meta = document.createElement("p"); meta.textContent = `${session.provider === "claude" ? "Claude Code" : "Codex"} · ${session.status} · Current task focus: ${session.task_key || "none"}`;
          const cwd = document.createElement("p"); cwd.className = "fg-muted"; cwd.textContent = session.cwd;
          card.append(title, meta, cwd, button("Open terminal", () => connect(session.id)));
          if (session.status === "running") card.append(button("Stop agent", () => lifecycle("stop", session.id)));
          else if (session.can_resume) card.append(button("Resume conversation", () => lifecycle("resume", session.id)));
          if (session.error) { const error = document.createElement("p"); error.className = "session-error"; error.textContent = session.error; card.append(error); }
          list.append(card);
        }
      } catch (error) { if (generation === listGeneration) message($("session-list-message"), error.message, true); }
    }
    if (page) {
      const attachment = $("session-attachment"), provider = $("session-provider"), start = $("session-start");
      function attachmentChanged() { const item = items.find(item => item.key === attachment.value); $("session-cwd").value = item?.repo_path || ""; }
      attachment.addEventListener("change", attachmentChanged);
      attachmentChanged();
      document.querySelectorAll("[data-planning-scope]").forEach(element => element.addEventListener("click", () => { attachment.value = element.dataset.planningScope; attachmentChanged(); $("session-scope").value = attachment.value; loadList(); $("session-launch").scrollIntoView({ behavior: "smooth", block: "center" }); provider.focus(); }));
      $("sessions-refresh").addEventListener("click", loadList);
      $("session-scope").addEventListener("change", loadList);
      loadList();
      const listTimer = setInterval(() => { if (!document.hidden) loadList(); }, 4000);
      root.addEventListener("pagehide", () => clearInterval(listTimer));
      document.addEventListener("visibilitychange", () => { if (!document.hidden) loadList(); });
      request("/api/sessions/capabilities").then(result => {
        provider.replaceChildren();
        for (const agent of result.providers) { const option = new Option(`${agent.label}${agent.available ? "" : " (unavailable)"}`, agent.id); option.disabled = !agent.available; provider.add(option); }
        const available = result.providers.find(agent => agent.available);
        provider.disabled = !available;
        if (available) provider.value = available.id;
        start.disabled = !available || !attachment.value;
        $("session-provider-help").textContent = result.providers.filter(agent => agent.reason || !agent.available).map(agent => `${agent.label}: ${agent.reason || "not installed"}`).join(" · ");
        if (!available) message($("session-launch-message"), "Install Claude Code or Codex, then relaunch Onigiri to start a session.", true);
      }).catch(error => message($("session-launch-message"), error.message, true));
      $("session-launch").addEventListener("submit", async event => {
        event.preventDefault();
        if (start.disabled) return;
        const data = new FormData(event.target);
        start.disabled = true;
        message($("session-launch-message"), "Starting agent…");
        try {
          const session = await request("/api/sessions", { item_key: data.get("item_key"), provider: data.get("provider"), cwd: data.get("cwd"), prompt: data.get("prompt") });
          message($("session-launch-message"), "Session started.");
          await connect(session.id);
          await loadList();
        } catch (error) { message($("session-launch-message"), `${error.message} Check saved sessions before retrying.`, true); loadList(); }
        finally { start.disabled = false; }
      });
    }
    try { const saved = JSON.parse(stored() || "null"); if (saved?.id) { selected = { id: saved.id }; if (saved.open) connect(saved.id); else showDrawer(false); } } catch (_) { /* A stale local preference must not block the page. */ }
  });
})(typeof window === "undefined" ? globalThis : window);
